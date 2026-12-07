"""Code-owned contracts joining ASR, diarization, alignment and provenance."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AttributionStatus = Literal["attributed", "ambiguous", "overlap", "unknown"]
SpeakerRole = Literal["doctor", "patient", "caregiver", "clinician_other", "other", "unknown"]


class FinalizedAudioAsset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    recording_id: uuid.UUID
    original_path: Path
    canonical_pcm_path: Path
    storage_uri: str
    canonical_storage_uri: str
    original_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    canonical_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(gt=0)
    duration_ms: int = Field(gt=0)
    sample_rate: int = Field(gt=0)
    channels: int = Field(gt=0)


class AsrWord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    word_id: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    source_chunk_id: str = Field(min_length=1, max_length=100)
    provider_word_id: str | None = Field(default=None, max_length=200)
    provider_speaker_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _valid_range(self) -> AsrWord:
        if self.end_ms <= self.start_ms:
            raise ValueError("ASR word end must follow start")
        return self


class AsrTranscript(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1)
    words: tuple[AsrWord, ...]
    duration_ms: int = Field(gt=0)
    provider: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=255)
    provider_request_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _ordered_words(self) -> AsrTranscript:
        if not self.words:
            raise ValueError("ASR transcript must contain word annotations")
        starts = [word.start_ms for word in self.words]
        if starts != sorted(starts):
            raise ValueError("ASR words must be time ordered")
        if len({word.word_id for word in self.words}) != len(self.words):
            raise ValueError("ASR word ids must be unique")
        return self


class SpeakerSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    span_id: str = Field(min_length=1, max_length=100)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    speaker_cluster_id: str = Field(min_length=1, max_length=64)
    is_overlap: bool = False

    @model_validator(mode="after")
    def _valid_range(self) -> SpeakerSpan:
        if self.end_ms <= self.start_ms:
            raise ValueError("speaker span end must follow start")
        return self


class AttributedWord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    word: AsrWord
    speaker_cluster_ids: tuple[str, ...] = ()
    attribution_status: AttributionStatus


class AttributedUtterance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    utterance_id: str = Field(min_length=1, max_length=100)
    word_ids: tuple[str, ...]
    text: str = Field(min_length=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    speaker_cluster_id: str | None = Field(default=None, max_length=64)
    attribution_status: AttributionStatus

    @model_validator(mode="after")
    def _valid_utterance(self) -> AttributedUtterance:
        if self.end_ms <= self.start_ms or not self.word_ids:
            raise ValueError("utterance must have words and a valid time range")
        return self


class SpeakerRoleAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker_cluster_id: str = Field(min_length=1, max_length=64)
    role: SpeakerRole
    evidence_utterance_ids: tuple[str, ...] = ()
    source: Literal["llm", "fallback", "clinician"] = "llm"


class FinalTranscription(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1)
    rendered_text: str = Field(min_length=1)
    duration_ms: int = Field(gt=0)
    words: tuple[AttributedWord, ...]
    speaker_spans: tuple[SpeakerSpan, ...]
    utterances: tuple[AttributedUtterance, ...]
    role_assignments: tuple[SpeakerRoleAssignment, ...]
    asr_provider: str = Field(min_length=1, max_length=100)
    asr_model: str = Field(min_length=1, max_length=255)
    diarization_model: str = Field(min_length=1, max_length=255)
    provider_request_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _references_are_valid(self) -> FinalTranscription:
        word_ids = {item.word.word_id for item in self.words}
        for utterance in self.utterances:
            if not set(utterance.word_ids).issubset(word_ids):
                raise ValueError("utterance references unknown words")
        speakers = {span.speaker_cluster_id for span in self.speaker_spans}
        assigned = {assignment.speaker_cluster_id for assignment in self.role_assignments}
        if speakers != assigned:
            raise ValueError("role assignments must cover every speaker cluster")
        return self
