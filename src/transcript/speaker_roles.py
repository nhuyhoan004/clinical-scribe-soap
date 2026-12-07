"""LLM-assisted semantic role mapping for diarized speaker clusters."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache

from src.config import get_settings
from src.llm.base import LLMProviderError
from src.llm.factory import get_llm_provider
from src.llm.gateway import LLMGateway
from src.llm.prompts import get_prompt
from src.llm.request import LLMRequest
from src.transcript.diarization import (
    DiarizedSegment,
    DiarizedTranscription,
    SpeakerRoleClassificationOutput,
    validate_role_classification,
)

PROMPT_NAME = "speaker_role_classifier"
PROMPT_VERSION = "v2"
_EDGE_SEGMENTS_PER_SPEAKER = 3
_ROLE_SIGNAL_CUES = (
    "?",
    "tôi bị",
    "tôi đau",
    "tôi thấy",
    "em bị",
    "cháu bị",
    "anh ấy",
    "chị ấy",
    "con tôi",
    "mẹ tôi",
    "bố tôi",
    "khám",
    "huyết áp",
    "nhiệt độ",
    "xét nghiệm",
    "đánh giá",
    "chẩn đoán",
    "kế hoạch",
    "điều trị",
    "uống",
    "liều",
    "tái khám",
)


class SpeakerRoleClassificationError(RuntimeError):
    """The role classifier was unavailable or returned an unsafe mapping."""


@dataclass(frozen=True, slots=True)
class SpeakerRoleClassifierResult:
    output: SpeakerRoleClassificationOutput
    model: str
    prompt_version: str = PROMPT_VERSION


@lru_cache(maxsize=1)
def _default_gateway() -> LLMGateway:
    settings = get_settings()
    model = settings.speaker_classifier_model.strip() or None
    # Đây là một lời gọi LLM, nên luôn dùng provider/key/base chung của AI Core.
    provider = get_llm_provider(model=model)
    return LLMGateway(
        provider=provider,
        retries=0,
        timeout_seconds=settings.speaker_classifier_timeout_seconds,
        allow_fallback_provider=False,
    )


@lru_cache(maxsize=1)
def _classifier_prompt_template() -> str:
    return get_prompt(PROMPT_NAME, PROMPT_VERSION).template


def manual_review_result(
    transcription: DiarizedTranscription,
    *,
    model: str = "classifier-unavailable",
) -> SpeakerRoleClassifierResult:
    """Create a complete neutral mapping when semantic classification degrades."""

    return SpeakerRoleClassifierResult(
        output=SpeakerRoleClassificationOutput(
            assignments=[
                {
                    "speaker_id": speaker_id,
                    "role": "unknown",
                    "evidence_segment_ids": [],
                    "requires_review": True,
                }
                for speaker_id in sorted(transcription.speaker_ids)
            ]
        ),
        model=model,
    )


async def classify_speaker_roles(
    transcription: DiarizedTranscription,
    *,
    gateway: LLMGateway | None = None,
    safety_identifier: str | None = None,
) -> SpeakerRoleClassifierResult:
    """Classify whole speaker clusters; never rewrite individual segments."""

    settings = get_settings()
    active_gateway = gateway or _default_gateway()
    selected_segments = _select_role_segments(
        transcription,
        max_segments=settings.speaker_classifier_max_segments,
        max_chars=settings.speaker_classifier_max_input_chars,
    )
    request = LLMRequest(
        instructions=_classifier_prompt_template(),
        user_content=json.dumps(
            {
                "speaker_ids": sorted(transcription.speaker_ids),
                "segments": [
                    {
                        "segment_id": segment.segment_id,
                        "speaker_id": segment.speaker_id,
                        "text": segment.text,
                    }
                    for segment in selected_segments
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        purpose="speaker_role_classification",
        stage="stt_speaker_roles",
        safety_identifier=safety_identifier,
        max_completion_tokens=settings.speaker_classifier_max_tokens,
    )
    try:
        output = await active_gateway.structured(request, SpeakerRoleClassificationOutput)
        output = _canonicalize_role_evidence(selected_segments, output)
        validate_role_classification(transcription, output)
    except (LLMProviderError, TypeError, ValueError) as error:
        raise SpeakerRoleClassificationError("Không xác định được vai trò người nói trong bản ghi âm") from error

    provider = getattr(active_gateway, "provider", None)
    model = str(getattr(provider, "model", "injected"))
    return SpeakerRoleClassifierResult(output=output, model=model)


def _select_role_segments(
    transcription: DiarizedTranscription,
    *,
    max_segments: int,
    max_chars: int,
) -> tuple[DiarizedSegment, ...]:
    """Select a bounded classifier view without mutating canonical transcript text."""

    segments = tuple(transcription.segments)
    if len(segments) <= max_segments and sum(len(item.text) for item in segments) <= max_chars:
        return segments

    by_speaker: dict[str, list[int]] = {}
    for index, segment in enumerate(segments):
        by_speaker.setdefault(segment.speaker_id, []).append(index)

    selected: dict[int, DiarizedSegment] = {}
    used_chars = 0

    def add(index: int, *, mandatory_budget: int | None = None) -> None:
        nonlocal used_chars
        if index in selected or len(selected) >= max_segments or used_chars >= max_chars:
            return
        segment = segments[index]
        remaining = max_chars - used_chars
        limit = min(remaining, mandatory_budget) if mandatory_budget is not None else remaining
        if limit <= 0:
            return
        text = segment.text
        if len(text) > limit:
            if limit < 80 and mandatory_budget is None:
                return
            text = text[:limit].rstrip()
        if not text:
            return
        selected[index] = segment if text == segment.text else segment.model_copy(update={"text": text})
        used_chars += len(text)

    # Every speaker must be represented before any cluster receives extra turns.
    speakers = sorted(by_speaker)
    mandatory_budget = max(80, max_chars // max(1, len(speakers)))
    for speaker_id in speakers:
        add(by_speaker[speaker_id][0], mandatory_budget=mandatory_budget)

    # Preserve dialogue setup and conclusion for every cluster in round-robin order.
    for offset in range(_EDGE_SEGMENTS_PER_SPEAKER):
        for speaker_id in speakers:
            indexes = by_speaker[speaker_id]
            if offset < len(indexes):
                add(indexes[offset])
    for offset in range(1, _EDGE_SEGMENTS_PER_SPEAKER + 1):
        for speaker_id in speakers:
            indexes = by_speaker[speaker_id]
            if offset <= len(indexes):
                add(indexes[-offset])

    # Spend the remaining budget on turns carrying the strongest semantic role cues.
    informative = sorted(
        (index for index in range(len(segments)) if index not in selected),
        key=lambda index: (-_role_signal_score(segments[index].text), index),
    )
    for index in informative:
        add(index)

    return tuple(selected[index] for index in sorted(selected))


def _role_signal_score(text: str) -> int:
    value = text.casefold()
    score = sum(2 for cue in _ROLE_SIGNAL_CUES if cue in value)
    if 20 <= len(value) <= 500:
        score += 1
    return score


def _canonicalize_role_evidence(
    selected_segments: tuple[DiarizedSegment, ...],
    output: SpeakerRoleClassificationOutput,
) -> SpeakerRoleClassificationOutput:
    """Replace LLM-copied evidence IDs with selected code-owned cluster members.

    Models can shorten or mistype opaque IDs while still returning the correct
    semantic role; provenance must never depend on that copying behavior.
    """

    evidence_by_speaker: dict[str, list[str]] = {}
    for segment in selected_segments:
        evidence_by_speaker.setdefault(segment.speaker_id, []).append(segment.segment_id)
    return SpeakerRoleClassificationOutput(
        assignments=[
            assignment.model_copy(update={"evidence_segment_ids": evidence_by_speaker.get(assignment.speaker_id, [])})
            for assignment in output.assignments
        ]
    )
