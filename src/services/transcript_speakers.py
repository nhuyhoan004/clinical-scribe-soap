"""Persistence and deterministic correction of diarized speaker mappings."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.models.database import (
    Note,
    Transcript,
    TranscriptSegment,
    TranscriptSpeakerAssignment,
)
from src.transcript.diarization import (
    DiarizedSegment,
    DiarizedTranscription,
    SpeakerRole,
    render_diarized_transcript,
)
from src.transcript.normalizer import normalize_transcript
from src.transcript.speaker_roles import SpeakerRoleClassifierResult

ClinicalRole = Literal["doctor", "patient"]


class SpeakerMappingError(ValueError):
    """Invalid mapping supplied by a clinician or inconsistent stored data."""


class SpeakerMappingConflictError(SpeakerMappingError):
    """Mapping cannot be changed after downstream use or for this transcript."""


def persist_diarization(
    session: Session,
    *,
    transcript: Transcript,
    transcription: DiarizedTranscription,
    classifier_result: SpeakerRoleClassifierResult,
    mapping_ready: bool,
) -> None:
    """Persist provider segments and one LLM candidate per speaker cluster."""

    for ordinal, segment in enumerate(transcription.segments):
        session.add(
            TranscriptSegment(
                transcript_id=transcript.id,
                provider_segment_id=segment.segment_id,
                ordinal=ordinal,
                start_seconds=segment.start_seconds,
                end_seconds=segment.end_seconds,
                speaker_id=segment.speaker_id,
                text=segment.text,
            )
        )

    review_status = "suggested" if mapping_ready else "needs_review"
    for assignment in classifier_result.output.assignments:
        session.add(
            TranscriptSpeakerAssignment(
                transcript_id=transcript.id,
                speaker_id=assignment.speaker_id,
                suggested_role=assignment.role,
                assignment_source="llm",
                evidence_segment_ids=list(assignment.evidence_segment_ids),
                requires_review=assignment.requires_review or not mapping_ready,
                classifier_model=classifier_result.model,
                classifier_prompt_version=classifier_result.prompt_version,
                review_status=review_status,
            )
        )


def build_initial_diarization_view(
    transcription: DiarizedTranscription,
    classifier_result: SpeakerRoleClassifierResult,
    *,
    role_by_speaker: dict[str, SpeakerRole],
    mapping_ready: bool,
) -> dict[str, object]:
    """Build the upload response from values already held in memory.

    The upload path has just persisted these exact immutable segments and role
    candidates, so selecting both tables again after commit only adds database
    round trips. Later GET/correction paths still read the canonical DB state via
    :func:`build_diarization_view`.
    """

    review_status = "suggested" if mapping_ready else "needs_review"
    assignments = sorted(classifier_result.output.assignments, key=lambda item: item.speaker_id)
    return {
        "speaker_mapping": role_by_speaker,
        "speaker_assignments": [
            {
                "speaker_id": assignment.speaker_id,
                "suggested_role": assignment.role,
                "confirmed_role": None,
                "effective_role": assignment.role,
                "assignment_source": "llm",
                "evidence_segment_ids": list(assignment.evidence_segment_ids),
                "requires_review": assignment.requires_review or not mapping_ready,
                "review_status": review_status,
            }
            for assignment in assignments
        ],
        "segments": [
            {
                "segment_id": segment.segment_id,
                "start_seconds": segment.start_seconds,
                "end_seconds": segment.end_seconds,
                "speaker_id": segment.speaker_id,
                "role": role_by_speaker.get(segment.speaker_id),
                "text": segment.text,
            }
            for segment in transcription.segments
        ],
    }


def list_transcript_segments(session: Session, transcript_id: uuid.UUID) -> list[TranscriptSegment]:
    return list(
        session.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.transcript_id == transcript_id)
            .order_by(TranscriptSegment.ordinal)
        ).all()
    )


def list_speaker_assignments(session: Session, transcript_id: uuid.UUID) -> list[TranscriptSpeakerAssignment]:
    return list(
        session.scalars(
            select(TranscriptSpeakerAssignment)
            .where(TranscriptSpeakerAssignment.transcript_id == transcript_id)
            .order_by(TranscriptSpeakerAssignment.speaker_id)
        ).all()
    )


def effective_role(assignment: TranscriptSpeakerAssignment) -> str:
    return assignment.confirmed_role or assignment.suggested_role


def build_diarization_view(session: Session, transcript_id: uuid.UUID) -> dict[str, object]:
    """Build the clinician-only API view without exposing storage paths."""

    assignments = list_speaker_assignments(session, transcript_id)
    role_by_speaker = {assignment.speaker_id: effective_role(assignment) for assignment in assignments}
    segments = list_transcript_segments(session, transcript_id)
    return {
        "speaker_mapping": role_by_speaker,
        "speaker_assignments": [
            {
                "speaker_id": assignment.speaker_id,
                "suggested_role": assignment.suggested_role,
                "confirmed_role": assignment.confirmed_role,
                "effective_role": effective_role(assignment),
                "assignment_source": assignment.assignment_source,
                "evidence_segment_ids": assignment.evidence_segment_ids,
                "requires_review": assignment.requires_review,
                "review_status": assignment.review_status,
            }
            for assignment in assignments
        ],
        "segments": [
            {
                "segment_id": segment.provider_segment_id,
                "start_seconds": segment.start_seconds,
                "end_seconds": segment.end_seconds,
                "speaker_id": segment.speaker_id,
                "role": role_by_speaker.get(segment.speaker_id),
                "text": segment.text,
            }
            for segment in segments
        ],
    }


def confirm_transcript_speaker_mapping(
    session: Session,
    *,
    transcript: Transcript,
    mapping: dict[str, ClinicalRole],
    reviewer_user_id: uuid.UUID,
) -> Transcript:
    """Apply one clinician mapping to every stored segment without another AI call."""

    # Serialize against the short note-persistence transaction. The LLM runs
    # before that transaction, so this lock is held only while checking/updating
    # canonical state and prevents a note from linking to content changed mid-save.
    locked_transcript = session.scalar(select(Transcript).where(Transcript.id == transcript.id).with_for_update())
    if locked_transcript is None:
        raise SpeakerMappingConflictError("Transcript không còn tồn tại")
    transcript = locked_transcript

    if transcript.source != "recording":
        raise SpeakerMappingConflictError("Chỉ transcript tạo từ ghi âm mới có speaker mapping")
    if session.scalar(select(Note.id).where(Note.source_transcript_id == transcript.id).limit(1)) is not None:
        raise SpeakerMappingConflictError("Transcript đã được dùng để sinh note nên không thể đổi người nói")

    segments = list_transcript_segments(session, transcript.id)
    assignments = list_speaker_assignments(session, transcript.id)
    stored_speakers = {segment.speaker_id for segment in segments}
    if len(stored_speakers) != 2:
        raise SpeakerMappingError("Luồng SOAP hiện chỉ nhận bản ghi có đúng hai người nói")
    if set(mapping) != stored_speakers:
        raise SpeakerMappingError("Phải gán vai trò cho đúng và đủ mọi speaker trong bản ghi")
    if set(mapping.values()) != {"doctor", "patient"}:
        raise SpeakerMappingError("Hai speaker phải gồm đúng một bác sĩ và một bệnh nhân")
    if {assignment.speaker_id for assignment in assignments} != stored_speakers:
        raise SpeakerMappingConflictError("Dữ liệu speaker mapping đã lưu không đầy đủ")

    now = datetime.now(UTC)
    for assignment in assignments:
        assignment.confirmed_role = mapping[assignment.speaker_id]
        assignment.assignment_source = "clinician"
        assignment.requires_review = False
        assignment.review_status = "confirmed"
        assignment.reviewed_by_user_id = reviewer_user_id
        assignment.reviewed_at = now

    stored_transcription = DiarizedTranscription(
        text=transcript.raw_content or " ".join(segment.text for segment in segments),
        duration_seconds=max(segment.end_seconds for segment in segments),
        model="stored-diarization",
        segments=[
            DiarizedSegment(
                segment_id=segment.provider_segment_id,
                start_seconds=segment.start_seconds,
                end_seconds=segment.end_seconds,
                speaker_id=segment.speaker_id,
                text=segment.text,
            )
            for segment in segments
        ],
    )
    rendered = render_diarized_transcript(
        stored_transcription,
        {speaker_id: role for speaker_id, role in mapping.items()},
        clinical_labels=True,
    )
    normalized = normalize_transcript(rendered).normalized_text
    if len(normalized) > get_settings().stt_max_transcript_chars:
        raise SpeakerMappingError("Transcript sau khi gán người nói vượt giới hạn xử lý")

    transcript.content = normalized
    transcript.processing_status = "ready"
    transcript.speaker_mapping_status = "confirmed"
    session.flush()
    return transcript
