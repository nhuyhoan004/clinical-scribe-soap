"""One-pass final STT orchestration; all joins and validation are code-owned."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from src.stt.alignment import attribute_provider_speakers
from src.stt.contracts import (
    AttributedUtterance,
    FinalizedAudioAsset,
    FinalTranscription,
    SpeakerRoleAssignment,
)
from src.stt.providers.base import FileTranscriber
from src.stt.providers.gemini import GeminiFileTranscriber
from src.stt.utterances import build_utterances
from src.transcript.diarization import ROLE_LABELS, DiarizedSegment, DiarizedTranscription
from src.transcript.speaker_roles import SpeakerRoleClassificationError, classify_speaker_roles

if TYPE_CHECKING:
    from src.llm.gateway import LLMGateway

logger = logging.getLogger(__name__)


class STTOrchestrator:
    def __init__(
        self,
        *,
        transcriber: FileTranscriber | None = None,
        speaker_gateway: LLMGateway | None = None,
    ) -> None:
        self.transcriber = transcriber or GeminiFileTranscriber()
        self.speaker_gateway = speaker_gateway

    async def run(
        self,
        audio: FinalizedAudioAsset,
        *,
        safety_identifier: str | None = None,
    ) -> FinalTranscription:
        asr = await self.transcriber.transcribe(audio)
        attributed_words, speaker_spans = attribute_provider_speakers(asr.words)
        if not speaker_spans:
            raise ValueError("final transcription has no speaker annotations")
        utterances = build_utterances(attributed_words)
        if not utterances:
            raise ValueError("final transcription has no utterances")
        roles = await self._classify_roles(
            utterances,
            speaker_ids=sorted({span.speaker_cluster_id for span in speaker_spans}),
            duration_ms=audio.duration_ms,
            safety_identifier=safety_identifier,
        )
        rendered = _render_utterances(utterances, roles)
        return FinalTranscription(
            text=asr.text,
            rendered_text=rendered,
            duration_ms=audio.duration_ms,
            words=attributed_words,
            speaker_spans=speaker_spans,
            utterances=utterances,
            role_assignments=roles,
            asr_provider=asr.provider,
            asr_model=asr.model,
            diarization_model=f"{asr.model}:provider-speaker-diarization",
            provider_request_ids=asr.provider_request_ids,
        )

    async def _classify_roles(
        self,
        utterances: tuple[AttributedUtterance, ...],
        *,
        speaker_ids: list[str],
        duration_ms: int,
        safety_identifier: str | None,
    ) -> tuple[SpeakerRoleAssignment, ...]:
        segments = [
            DiarizedSegment(
                segment_id=item.utterance_id,
                start_seconds=item.start_ms / 1000,
                end_seconds=item.end_ms / 1000,
                speaker_id=item.speaker_cluster_id,
                text=item.text,
            )
            for item in utterances
            if item.speaker_cluster_id is not None
        ]
        represented = {segment.speaker_id for segment in segments}
        if not segments or represented != set(speaker_ids):
            return _fallback_roles(speaker_ids)
        transcription = DiarizedTranscription(
            text=" ".join(segment.text for segment in segments),
            duration_seconds=duration_ms / 1000,
            segments=tuple(segments),
            model="gemini-provider-speaker-diarization",
        )
        try:
            result = await classify_speaker_roles(
                transcription,
                gateway=self.speaker_gateway,
                safety_identifier=safety_identifier,
            )
        except SpeakerRoleClassificationError:
            logger.warning("Speaker role classification failed; using neutral cluster labels")
            return _fallback_roles(speaker_ids)
        assignments = tuple(
            SpeakerRoleAssignment(
                speaker_cluster_id=assignment.speaker_id,
                role=assignment.role if not assignment.requires_review else "unknown",
                evidence_utterance_ids=tuple(assignment.evidence_segment_ids),
                source="llm",
            )
            for assignment in sorted(result.output.assignments, key=lambda item: item.speaker_id)
        )
        return _reconcile_two_party_roles(assignments, utterances)


def _fallback_roles(speaker_ids: list[str]) -> tuple[SpeakerRoleAssignment, ...]:
    return tuple(
        SpeakerRoleAssignment(speaker_cluster_id=speaker_id, role="unknown", source="fallback")
        for speaker_id in speaker_ids
    )


def _reconcile_two_party_roles(
    assignments: tuple[SpeakerRoleAssignment, ...],
    utterances: tuple[AttributedUtterance, ...],
) -> tuple[SpeakerRoleAssignment, ...]:
    """Correct a narrow caregiver-vs-doctor ambiguity using dialogue structure.

    ASR errors around Vietnamese kinship/address terms can make an LLM call the
    questioner a caregiver. For an exactly two-cluster encounter, a direct
    clinical question immediately answered by the other cluster's first-person
    symptom report, plus a clinician workflow cue, is stronger evidence. This
    rule deliberately does not run for three-party encounters.
    """

    if len(assignments) != 2:
        return assignments
    patients = [item for item in assignments if item.role == "patient"]
    if len(patients) != 1:
        return assignments
    patient = patients[0]
    candidate = next(item for item in assignments if item.speaker_cluster_id != patient.speaker_cluster_id)
    if candidate.role not in {"caregiver", "other", "unknown"}:
        return assignments

    ordered = [item for item in utterances if item.speaker_cluster_id is not None]
    evidence: set[str] = set()
    has_question_answer = False
    for current, following in zip(ordered, ordered[1:]):
        if (
            current.speaker_cluster_id == candidate.speaker_cluster_id
            and "?" in current.text
            and following.speaker_cluster_id == patient.speaker_cluster_id
            and _is_first_person_symptom_report(following.text)
        ):
            has_question_answer = True
            evidence.update((current.utterance_id, following.utterance_id))

    candidate_text = " ".join(
        item.text.casefold() for item in ordered if item.speaker_cluster_id == candidate.speaker_cluster_id
    )
    workflow_cues = ("để xem", "để tôi", "khám", "kiểm tra", "bệnh gì", "đau ở đâu")
    if not has_question_answer or not any(cue in candidate_text for cue in workflow_cues):
        return assignments

    reconciled = SpeakerRoleAssignment(
        speaker_cluster_id=candidate.speaker_cluster_id,
        role="doctor",
        evidence_utterance_ids=tuple(sorted(set(candidate.evidence_utterance_ids) | evidence)),
        # The LLM remains the classifier of record; this deterministic guard
        # only reconciles its role under strict two-party dialogue evidence.
        source="llm",
    )
    return tuple(
        reconciled if item.speaker_cluster_id == candidate.speaker_cluster_id else item for item in assignments
    )


def _is_first_person_symptom_report(text: str) -> bool:
    value = f" {text.casefold()} "
    cues = (" tôi bị ", " tôi đang bị ", " tôi thấy ", " tôi đau ", " em bị ", " cháu bị ")
    return any(cue in value for cue in cues)


def _render_utterances(
    utterances: tuple[AttributedUtterance, ...],
    roles: tuple[SpeakerRoleAssignment, ...],
) -> str:
    role_by_speaker = {item.speaker_cluster_id: item.role for item in roles}
    speaker_order: dict[str, int] = {}
    lines: list[tuple[str, list[str]]] = []
    for utterance in utterances:
        speaker_id = utterance.speaker_cluster_id
        if speaker_id is None:
            label = "Chồng giọng" if utterance.attribution_status == "overlap" else "Không rõ người nói"
        else:
            speaker_order.setdefault(speaker_id, len(speaker_order) + 1)
            role = role_by_speaker.get(speaker_id, "unknown")
            label = ROLE_LABELS.get(role, f"Người nói {speaker_order[speaker_id]}")
        if lines and lines[-1][0] == label:
            lines[-1][1].append(utterance.text)
        else:
            lines.append((label, [utterance.text]))
    return "\n".join(f"{label}: {' '.join(parts)}" for label, parts in lines)
