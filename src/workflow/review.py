from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.completeness.models import ActionableReviewItem, MissingField
from src.extraction.event_models import EventExtractionIssue, ReviewCandidate
from src.icd.models import (
    ICDEligibilityOutput,
    ICDRetrievalMetadata,
    ICDRetrievalStatus,
    ICDSuggestion,
)
from src.soap.models import SOAPOutput


class _ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReviewWarning(_ReviewModel):
    """Structured deterministic warning surfaced at the human review boundary."""

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    field: str | None = None
    assessment_fact_id: str | None = None


class ReviewDecision(_ReviewModel):
    """External reviewer input; the AI workflow never creates or applies it."""

    action: Literal["approve", "request_revision"]
    reviewer_id: str | None = None
    comment: str | None = None


class ReviewPackage(_ReviewModel):
    """Presentation boundary over the final canonical Phase 1–4 outputs."""

    workflow_run_id: str | None = None
    clinical_fact_ids: list[str] = Field(default_factory=list)
    extraction_status: Literal["success", "degraded", "failed"]
    event_extraction_issues: list[EventExtractionIssue] = Field(default_factory=list)
    review_candidates: list[ReviewCandidate] = Field(default_factory=list)
    actionable_review_items: list[ActionableReviewItem] = Field(default_factory=list)
    missing_field_warnings: list[MissingField] = Field(default_factory=list)
    soap_output: SOAPOutput
    icd_eligibility: ICDEligibilityOutput
    icd_suggestions: list[ICDSuggestion] = Field(default_factory=list)
    icd_retrieval_status: ICDRetrievalStatus
    icd_retrieval_metadata: ICDRetrievalMetadata | None = None
    review_warnings: list[ReviewWarning] = Field(default_factory=list)
    status: Literal["pending_review"] = "pending_review"


__all__ = ["ReviewDecision", "ReviewPackage", "ReviewWarning"]
