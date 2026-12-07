"""Durable one-attempt STT job lifecycle and final provenance persistence."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from src.config import get_settings
from src.db.session import create_session_factory
from src.llm.request import make_safety_identifier
from src.models.database import (
    Recording,
    SttJob,
    Transcript,
    TranscriptSegment,
    TranscriptSpeakerAssignment,
    TranscriptSpeakerSpan,
    TranscriptUtterance,
    TranscriptWord,
)
from src.stt.audio import load_audio_asset
from src.stt.contracts import FinalTranscription
from src.stt.orchestrator import STTOrchestrator
from src.stt.providers.gemini import GeminiTranscriptionError
from src.transcript.normalizer import normalize_transcript

logger = logging.getLogger(__name__)
PIPELINE_VERSION = "stt_v3"


def create_stt_job(session: Session, *, recording: Recording) -> SttJob:
    settings = get_settings()
    job = SttJob(
        recording_id=recording.id,
        status="queued",
        attempt_count=0,
        pipeline_version=PIPELINE_VERSION,
        config_snapshot={
            "asr_model": settings.stt_model,
            "language": settings.stt_language,
            "chunk_minutes": settings.stt_chunk_minutes,
            "chunk_overlap_ms": settings.stt_chunk_overlap_ms,
            "diarization_model": f"{settings.stt_model}:provider-speaker-diarization",
        },
    )
    session.add(job)
    session.flush()
    return job


def claim_next_stt_job(factory: sessionmaker[Session] | None = None) -> uuid.UUID | None:
    active_factory = factory or create_session_factory()
    now = datetime.now(UTC)
    with active_factory() as session:
        session.execute(
            update(SttJob)
            .where(
                SttJob.status == "processing",
                SttJob.lease_expires_at.is_not(None),
                SttJob.lease_expires_at < now,
            )
            .values(status="failed", error_code="worker_lease_expired", finished_at=now, lease_expires_at=None)
        )
        job = session.scalar(
            select(SttJob)
            .where(SttJob.status == "queued", SttJob.attempt_count == 0)
            .order_by(SttJob.created_at, SttJob.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            session.commit()
            return None
        job.status = "processing"
        job.attempt_count = 1
        job.started_at = now
        job.lease_expires_at = now + timedelta(seconds=get_settings().stt_job_lease_seconds)
        job.error_code = None
        job_id = job.id
        session.commit()
        return job_id


async def process_claimed_stt_job(
    job_id: uuid.UUID,
    *,
    factory: sessionmaker[Session] | None = None,
    orchestrator: STTOrchestrator | None = None,
    storage_base: Path | None = None,
) -> None:
    active_factory = factory or create_session_factory()
    with active_factory() as session:
        job = session.get(SttJob, job_id)
        if job is None or job.status != "processing" or job.attempt_count != 1:
            return
        recording = session.get(Recording, job.recording_id)
        if recording is None:
            _fail_job(session, job, "recording_missing")
            session.commit()
            return
        if not all(
            (
                recording.canonical_storage_uri,
                recording.checksum_sha256,
                recording.canonical_checksum_sha256,
                recording.size_bytes,
                recording.duration_ms or recording.duration_seconds,
            )
        ):
            _fail_job(session, job, "recording_incomplete")
            session.commit()
            return
        asset = load_audio_asset(
            recording_id=recording.id,
            storage_uri=recording.storage_uri,
            canonical_storage_uri=recording.canonical_storage_uri,
            checksum_sha256=recording.checksum_sha256,
            canonical_checksum_sha256=recording.canonical_checksum_sha256,
            size_bytes=recording.size_bytes,
            duration_ms=recording.duration_ms or recording.duration_seconds * 1000,
            base=storage_base,
        )
        uploader_id = recording.uploaded_by_user_id

    try:
        final = await (orchestrator or STTOrchestrator()).run(
            asset,
            safety_identifier=make_safety_identifier(uploader_id),
        )
        if len(final.rendered_text) > get_settings().stt_max_transcript_chars:
            raise ValueError("transcript_too_long")
        with active_factory() as session:
            job = session.scalar(select(SttJob).where(SttJob.id == job_id).with_for_update())
            if job is None or job.status != "processing":
                return
            recording = session.get(Recording, job.recording_id)
            if recording is None:
                _fail_job(session, job, "recording_missing")
            else:
                transcript = persist_final_transcription(session, recording=recording, final=final)
                recording.transcription_model = final.asr_model
                job.transcript_id = transcript.id
                job.status = "succeeded"
                job.finished_at = datetime.now(UTC)
                job.lease_expires_at = None
                job.error_code = None
            session.commit()
    except Exception as error:
        code = _error_code(error)
        logger.warning("STT job failed: code=%s type=%s", code, type(error).__name__)
        with active_factory() as session:
            job = session.scalar(select(SttJob).where(SttJob.id == job_id).with_for_update())
            if job is not None and job.status == "processing":
                _fail_job(session, job, code)
                session.commit()


def persist_final_transcription(
    session: Session,
    *,
    recording: Recording,
    final: FinalTranscription,
) -> Transcript:
    # Speaker identity comes from Gemini word annotations + the role mapper. Never let the
    # pasted-text heuristic manufacture alternating doctor/patient labels when
    # acoustic diarization returned only one or uncertain speakers.
    normalized = normalize_transcript(
        final.rendered_text,
        infer_speaker_labels=False,
    ).normalized_text
    transcript = Transcript(
        encounter_id=recording.encounter_id,
        recording_id=recording.id,
        source="recording",
        raw_content=final.text,
        content=normalized,
        normalizer_version="v1",
        language="vi",
        processing_status="ready",
        speaker_mapping_status="suggested",
    )
    session.add(transcript)
    session.flush()

    word_ordinal = {item.word.word_id: index for index, item in enumerate(final.words)}
    role_by_speaker = {item.speaker_cluster_id: item.role for item in final.role_assignments}
    for ordinal, item in enumerate(final.words):
        session.add(
            TranscriptWord(
                transcript_id=transcript.id,
                word_id=item.word.word_id,
                ordinal=ordinal,
                text=item.word.text,
                start_ms=item.word.start_ms,
                end_ms=item.word.end_ms,
                speaker_cluster_ids=list(item.speaker_cluster_ids),
                attribution_status=item.attribution_status,
                source_chunk_id=item.word.source_chunk_id,
                provider_word_id=item.word.provider_word_id,
            )
        )
    for ordinal, span in enumerate(final.speaker_spans):
        session.add(
            TranscriptSpeakerSpan(
                transcript_id=transcript.id,
                span_id=span.span_id,
                ordinal=ordinal,
                start_ms=span.start_ms,
                end_ms=span.end_ms,
                speaker_cluster_id=span.speaker_cluster_id,
                is_overlap=span.is_overlap,
            )
        )
    for ordinal, utterance in enumerate(final.utterances):
        first = word_ordinal[utterance.word_ids[0]]
        last = word_ordinal[utterance.word_ids[-1]]
        speaker_id = utterance.speaker_cluster_id
        role = role_by_speaker.get(speaker_id, "unknown") if speaker_id else "unknown"
        session.add(
            TranscriptUtterance(
                transcript_id=transcript.id,
                utterance_id=utterance.utterance_id,
                ordinal=ordinal,
                text=utterance.text,
                start_ms=utterance.start_ms,
                end_ms=utterance.end_ms,
                speaker_cluster_id=speaker_id,
                role=role,
                attribution_status=utterance.attribution_status,
                first_word_ordinal=first,
                last_word_ordinal=last,
            )
        )
        session.add(
            TranscriptSegment(
                transcript_id=transcript.id,
                provider_segment_id=utterance.utterance_id,
                ordinal=ordinal,
                start_seconds=utterance.start_ms / 1000,
                end_seconds=utterance.end_ms / 1000,
                speaker_id=speaker_id or "unknown",
                text=utterance.text,
            )
        )
    for assignment in final.role_assignments:
        session.add(
            TranscriptSpeakerAssignment(
                transcript_id=transcript.id,
                speaker_id=assignment.speaker_cluster_id,
                suggested_role=assignment.role,
                assignment_source=assignment.source,
                evidence_segment_ids=list(assignment.evidence_utterance_ids),
                requires_review=False,
                classifier_model="speaker-role-classifier" if assignment.source == "llm" else "fallback",
                classifier_prompt_version="v2",
                review_status="suggested",
            )
        )
    session.flush()
    return transcript


async def stt_worker_loop(
    *,
    factory: sessionmaker[Session] | None = None,
    stop_event: asyncio.Event | None = None,
) -> None:
    active_factory = factory or create_session_factory()
    stop = stop_event or asyncio.Event()
    # Keep the provider client alive across jobs to reuse its connection pool.
    orchestrator = STTOrchestrator()
    while not stop.is_set():
        job_id = await asyncio.to_thread(claim_next_stt_job, active_factory)
        if job_id is None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=get_settings().stt_job_poll_seconds)
            except TimeoutError:
                pass
            continue
        await process_claimed_stt_job(job_id, factory=active_factory, orchestrator=orchestrator)


def _fail_job(session: Session, job: SttJob, code: str) -> None:
    job.status = "failed"
    job.error_code = code[:100]
    job.finished_at = datetime.now(UTC)
    job.lease_expires_at = None
    session.flush()


def _error_code(error: Exception) -> str:
    if isinstance(error, GeminiTranscriptionError):
        return error.code
    if str(error) == "transcript_too_long":
        return "transcript_too_long"
    return "pipeline_failed"
