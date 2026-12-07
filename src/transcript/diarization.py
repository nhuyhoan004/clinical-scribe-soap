"""Code-owned contracts for diarized speech-to-text output.

The transcription provider owns acoustic speaker clusters (``A``, ``B`` ...).
The role classifier may only suggest one role for each whole cluster.  Applying
that mapping and rendering the canonical ``Bác sĩ:``/``Bệnh nhân:`` transcript
remain deterministic code so an LLM can never rewrite text or timestamps.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SpeakerRole = Literal["doctor", "patient", "caregiver", "clinician_other", "other", "unknown"]

_CLINICAL_LABELS: dict[str, str] = {
    "doctor": "Bác sĩ",
    "patient": "Bệnh nhân",
}

# Nhãn đầy đủ dùng khi render transcript từ các lượt đã lưu. Để ở đây thay vì
# trong orchestrator để tầng service sửa transcript không phải kéo theo cả stack
# STT (soundfile, google-genai) chỉ vì một bảng chữ.
ROLE_LABELS: dict[str, str] = {
    "doctor": "Bác sĩ",
    "patient": "Bệnh nhân",
    "caregiver": "Người chăm sóc",
    "clinician_other": "Nhân viên y tế",
    "other": "Người khác",
}


class DiarizedSegment(BaseModel):
    """One immutable provider segment with acoustic speaker identity."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    segment_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    speaker_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    text: str = Field(min_length=1)

    @field_validator("segment_id", "speaker_id", "text", mode="before")
    @classmethod
    def _strip_text_fields(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("text")
    @classmethod
    def _one_line_segment_text(cls, value: str) -> str:
        # A provider newline must not be able to inject a second speaker header.
        return " ".join(value.split())

    @model_validator(mode="after")
    def _end_follows_start(self) -> DiarizedSegment:
        if self.end_seconds <= self.start_seconds:
            raise ValueError("segment end_seconds must be greater than start_seconds")
        return self


class DiarizedTranscription(BaseModel):
    """Structured result returned by the audio transcription adapter."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    text: str
    duration_seconds: float = Field(ge=0)
    segments: tuple[DiarizedSegment, ...]
    model: str = Field(min_length=1, max_length=255)

    @field_validator("text", "model", mode="before")
    @classmethod
    def _strip_strings(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _validate_segments(self) -> DiarizedTranscription:
        ids = [segment.segment_id for segment in self.segments]
        if len(ids) != len(set(ids)):
            raise ValueError("diarized segment ids must be unique")
        starts = [segment.start_seconds for segment in self.segments]
        if starts != sorted(starts):
            raise ValueError("diarized segments must be ordered by start time")
        if self.segments and not self.text:
            raise ValueError("a transcription with segments must include combined text")
        return self

    @property
    def speaker_ids(self) -> frozenset[str]:
        return frozenset(segment.speaker_id for segment in self.segments)


class SpeakerRoleAssignment(BaseModel):
    """Candidate role for one complete acoustic speaker cluster."""

    model_config = ConfigDict(extra="forbid")

    speaker_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    role: SpeakerRole
    evidence_segment_ids: list[str]
    requires_review: bool


class SpeakerRoleClassificationOutput(BaseModel):
    """Strict structured output of the speaker-role LLM call."""

    model_config = ConfigDict(extra="forbid")

    assignments: list[SpeakerRoleAssignment]

    @model_validator(mode="after")
    def _speaker_assignments_are_unique(self) -> SpeakerRoleClassificationOutput:
        speaker_ids = [assignment.speaker_id for assignment in self.assignments]
        if len(speaker_ids) != len(set(speaker_ids)):
            raise ValueError("each speaker_id must have exactly one assignment")
        return self


def validate_role_classification(
    transcription: DiarizedTranscription,
    classification: SpeakerRoleClassificationOutput,
) -> dict[str, SpeakerRole]:
    """Validate LLM references and return the code-owned cluster mapping."""

    expected_speakers = transcription.speaker_ids
    received_speakers = frozenset(assignment.speaker_id for assignment in classification.assignments)
    if received_speakers != expected_speakers:
        raise ValueError("speaker-role output must assign every and only provider speaker")

    segment_speakers = {segment.segment_id: segment.speaker_id for segment in transcription.segments}
    for assignment in classification.assignments:
        if len(assignment.evidence_segment_ids) != len(set(assignment.evidence_segment_ids)):
            raise ValueError("speaker-role evidence ids must be unique")
        for segment_id in assignment.evidence_segment_ids:
            if segment_speakers.get(segment_id) != assignment.speaker_id:
                raise ValueError("speaker-role evidence must belong to the assigned speaker")

    return {assignment.speaker_id: assignment.role for assignment in classification.assignments}


def classification_is_ready(classification: SpeakerRoleClassificationOutput) -> bool:
    """Only an unambiguous two-person doctor/patient mapping is AI-ready."""

    if len(classification.assignments) != 2:
        return False
    if any(assignment.requires_review for assignment in classification.assignments):
        return False
    if any(not assignment.evidence_segment_ids for assignment in classification.assignments):
        return False
    return {assignment.role for assignment in classification.assignments} == {"doctor", "patient"}


def render_diarized_transcript(
    transcription: DiarizedTranscription,
    mapping: dict[str, SpeakerRole],
    *,
    clinical_labels: bool,
) -> str:
    """Render provider text without letting role classification alter content."""

    turns: list[tuple[str, list[str]]] = []
    for segment in transcription.segments:
        role = mapping.get(segment.speaker_id, "unknown")
        label = _CLINICAL_LABELS.get(role) if clinical_labels else None
        rendered_label = label or f"Người nói {segment.speaker_id}"
        if turns and turns[-1][0] == rendered_label:
            turns[-1][1].append(segment.text)
        else:
            turns.append((rendered_label, [segment.text]))
    return "\n".join(f"{label}: {' '.join(parts)}" for label, parts in turns)
