from typing import Literal, TypedDict

from pydantic import BaseModel, Field

from src.completeness.models import (
    ActionableReviewHistoryEntry,
    ActionableReviewItem,
    ClarificationHistoryEntry,
    ClarificationQuestion,
    EventCompletenessOutput,
    MissingFieldDiagnostic,
)
from src.completeness.models import MissingField as CompletenessMissingField
from src.extraction.event_models import ClinicalEventsOutput, EventExtractionIssue
from src.extraction.models import ClinicalFactsOutput
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE, ReviewProfile
from src.guardrails.models import GuardrailDecision
from src.icd.models import (
    ICDEligibilityOutput,
    ICDRetrievalMetadata,
    ICDRetrievalStatus,
    ICDSuggestion,
)
from src.soap.models import SOAPOutput, SOAPRenderContext
from src.transcript import TranscriptNormalizationResult
from src.transcript.language import TranscriptLanguageValidation
from src.workflow.review import ReviewPackage

WorkflowBoundaryStatus = Literal[
    "processing",
    "policy_review_required",
    "unsupported_language",
    "facts_extracted",
    "facts_routed",
    "extraction_failed",
    "needs_clarification",
    "clarification_exhausted",
    "actionable_review_exhausted",
    "ready_for_soap",
    "soap_generated",
    "ready_for_icd",
    "soap_failed",
    "no_usable_facts",
    "ready_for_review",
    "pending_review",
]
ExtractionStatus = Literal["not_run", "success", "degraded", "failed"]


class ClinicalNoteState(TypedDict, total=False):
    workflow_run_id: str | None
    transcript: str
    review_profile: ReviewProfile
    safety_identifier: str | None
    guardrail_decision: GuardrailDecision | None
    normalized_text: str
    normalization: TranscriptNormalizationResult | None
    language_validation: TranscriptLanguageValidation | None
    clinical_facts: ClinicalFactsOutput | None
    clinical_events: ClinicalEventsOutput | None
    event_extraction_issues: list[EventExtractionIssue]
    extraction_schema_version: Literal["2.2", "2.3"] | None
    extraction_status: ExtractionStatus
    soap_output: SOAPOutput | None
    soap_context: SOAPRenderContext | None
    icd_eligibility: ICDEligibilityOutput | None
    icd_suggestions: list[ICDSuggestion]
    icd_retrieval_status: ICDRetrievalStatus
    icd_retrieval_metadata: ICDRetrievalMetadata | None
    review_package: ReviewPackage | None
    completeness_output: EventCompletenessOutput | None
    missing_fields: list[CompletenessMissingField]
    has_blocking_missing_fields: bool
    actionable_review_items: list[ActionableReviewItem]
    has_blocking_review_items: bool
    actionable_review_round: int
    max_actionable_review_rounds: int
    actionable_review_history: list[ActionableReviewHistoryEntry]
    resolved_actionable_review_keys: list[str]
    ready_for_generation: bool
    clarification_questions: list[ClarificationQuestion]
    missing_field_diagnostics: list[MissingFieldDiagnostic]
    clarification_round: int
    max_clarification_rounds: int
    clarification_history: list[ClarificationHistoryEntry]
    workflow_status: WorkflowBoundaryStatus
    errors: list[str]


class ClinicalWorkflowResult(BaseModel):
    """Stable external result contract shared by every terminal workflow path."""

    workflow_run_id: str | None = Field(
        default=None,
        description="Optional caller-supplied workflow run identifier copied into the review package.",
    )
    transcript: str = Field(default="", description="Raw Vietnamese encounter transcript from the user.")
    review_profile: ReviewProfile = Field(
        default=DEFAULT_REVIEW_PROFILE,
        description=(
            "How strictly reviewable events are withheld from the draft. 'strict' keeps the "
            "established behaviour; 'minimal' keeps them in the draft and marks them instead."
        ),
    )
    safety_identifier: str | None = Field(default=None)
    guardrail_decision: GuardrailDecision | None = Field(
        default=None,
        description="PHI-free policy decision made before clinical processing.",
    )
    normalized_text: str = Field(default="", description="Normalized transcript text used by downstream extractors.")
    normalization: TranscriptNormalizationResult | None = Field(
        default=None,
        description="Speaker turns and offset map from normalized text back to the raw transcript.",
    )
    language_validation: TranscriptLanguageValidation | None = Field(
        default=None,
        description="Deterministic Vietnamese-only input-language decision.",
    )
    clinical_facts: ClinicalFactsOutput | None = Field(
        default=None,
        description="Canonical rich clinical facts resolved from the normalized transcript.",
    )
    clinical_events: ClinicalEventsOutput | None = Field(
        default=None,
        description="Canonical clinical-event extraction output.",
    )
    event_extraction_issues: list[EventExtractionIssue] = Field(
        default_factory=list,
        description="Clinical-event grounding and validation issues.",
    )
    extraction_schema_version: Literal["2.2", "2.3"] | None = Field(
        default=None,
        description="Extraction contract version used for this workflow run.",
    )
    extraction_status: ExtractionStatus = Field(
        default="not_run",
        description="Canonical extractor status: not_run, success, degraded, or failed.",
    )
    soap_output: SOAPOutput | None = Field(
        default=None,
        description="Canonical structured SOAP draft grounded in resolved clinical facts.",
    )
    soap_context: SOAPRenderContext | None = Field(
        default=None,
        description="Non-identifying encounter context used to select a SOAP template and examples.",
    )
    icd_eligibility: ICDEligibilityOutput | None = Field(
        default=None,
        description="Deterministic eligibility decisions for resolved doctor Assessments.",
    )
    icd_suggestions: list[ICDSuggestion] = Field(
        default_factory=list,
        description="Canonical catalog-grounded ICD suggestions for human review.",
    )
    icd_retrieval_status: ICDRetrievalStatus = Field(
        default="not_run",
        description="Whether ICD retrieval was skipped, matched, abstained, degraded, unavailable, or failed.",
    )
    icd_retrieval_metadata: ICDRetrievalMetadata | None = Field(
        default=None,
        description="Serializable ICD retriever/backend/catalog metadata and explicit errors.",
    )
    review_package: ReviewPackage | None = Field(
        default=None,
        description="Deterministic final package presented to a human reviewer; never an approval decision.",
    )
    completeness_output: EventCompletenessOutput | None = Field(
        default=None,
        description="Native event completeness decision and generation readiness gate.",
    )
    missing_fields: list[CompletenessMissingField] = Field(
        default_factory=list,
        description="Documentation fields missing from resolved clinical facts.",
    )
    has_blocking_missing_fields: bool = Field(
        default=False,
        description="Whether completeness found at least one blocking missing field.",
    )
    actionable_review_items: list[ActionableReviewItem] = Field(
        default_factory=list,
        description="Minimal clinical ambiguities requiring an explicit clinician action.",
    )
    has_blocking_review_items: bool = Field(
        default=False,
        description="Whether unresolved review-sensitive information blocks SOAP and ICD generation.",
    )
    actionable_review_round: int = Field(
        default=0,
        ge=0,
        description="Number of clinician actionable-review responses applied in this workflow run.",
    )
    max_actionable_review_rounds: int = Field(
        default=2,
        ge=1,
        description="Maximum actionable-review responses before the workflow stops safely.",
    )
    actionable_review_history: list[ActionableReviewHistoryEntry] = Field(
        default_factory=list,
        description="Auditable actionable-review requests, clinician decisions, and applied turns.",
    )
    resolved_actionable_review_keys: list[str] = Field(
        default_factory=list,
        description="Stable keys of review items explicitly resolved by the clinician.",
    )
    ready_for_generation: bool = Field(
        default=False,
        description="True only when neither missing fields nor actionable review items block generation.",
    )
    clarification_questions: list[ClarificationQuestion] = Field(
        default_factory=list,
        description="Deterministic questions for detected blocking fields.",
    )
    missing_field_diagnostics: list[MissingFieldDiagnostic] = Field(
        default_factory=list,
        description="Deterministic reasons explaining why each completeness field is missing.",
    )
    clarification_round: int = Field(
        default=0,
        ge=0,
        description="Number of human clarification responses already applied to the transcript.",
    )
    max_clarification_rounds: int = Field(
        default=2,
        ge=1,
        description="Maximum clarification responses before the workflow stops safely.",
    )
    clarification_history: list[ClarificationHistoryEntry] = Field(
        default_factory=list,
        description="Auditable HITL requests and responses applied during this workflow run.",
    )
    workflow_status: WorkflowBoundaryStatus = Field(
        default="processing",
        description="Phase boundary status exposed to the next workflow stage.",
    )
    errors: list[str] = Field(default_factory=list, description="Recoverable errors collected during graph execution.")


def initialize_workflow_state(
    transcript: str,
    workflow_run_id: str | None = None,
    safety_identifier: str | None = None,
    soap_context: SOAPRenderContext | dict | None = None,
    review_profile: ReviewProfile | None = None,
) -> ClinicalNoteState:
    """Create the complete canonical state before the first graph transition."""

    return ClinicalWorkflowResult(
        workflow_run_id=workflow_run_id,
        transcript=transcript,
        safety_identifier=safety_identifier,
        soap_context=soap_context,
        review_profile=review_profile or DEFAULT_REVIEW_PROFILE,
    ).model_dump(mode="python")


def validate_workflow_result(state: ClinicalNoteState) -> ClinicalWorkflowResult:
    return ClinicalWorkflowResult.model_validate(state)


def serialize_state(state: ClinicalNoteState | ClinicalWorkflowResult) -> str:
    if isinstance(state, ClinicalWorkflowResult):
        model = state
    else:
        model = validate_workflow_result(state)
    return model.model_dump_json()
