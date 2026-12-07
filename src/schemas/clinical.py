from typing import Literal

from pydantic import BaseModel, Field

from src.extraction.models import SourceSpan


class ExtractedEntity(BaseModel):
    """Legacy API schema retained outside the canonical AI workflow."""

    label: Literal[
        "symptom",
        "onset",
        "medical_history",
        "allergy",
        "medication",
        "vital_sign",
        "lab_result",
    ]
    text: str
    source_span: SourceSpan


class SOAPDraft(BaseModel):
    subjective: str = Field(default="chưa ghi nhận")
    objective: str = Field(default="chưa ghi nhận")
    assessment: str = Field(default="Bản nháp, cần bác sĩ rà soát")
    plan: str = Field(default="chưa ghi nhận")


class MissingField(BaseModel):
    field: str
    reason: str


class ICDSuggestion(BaseModel):
    code: str
    description: str
    source: str
    confidence: float = Field(ge=0.0, le=1.0)


class ReviewGate(BaseModel):
    requires_human_review: bool = True
    disclaimer: str = "Bản nháp AI, bác sĩ phải rà soát và ký duyệt trước khi lưu."


class GroundingReport(BaseModel):
    supported: bool = True
    unsupported_claims: list[str] = Field(default_factory=list)


class CriticFeedback(BaseModel):
    requires_retry: bool = False
    comments: list[str] = Field(default_factory=list)


__all__ = [
    "CriticFeedback",
    "ExtractedEntity",
    "GroundingReport",
    "ICDSuggestion",
    "MissingField",
    "ReviewGate",
    "SOAPDraft",
    "SourceSpan",
]
