import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.extraction.event_models import (
    DocumentationContext,
    EventExtractionIssue,
    EventType,
    Polarity,
    QualifierType,
    TemporalStatus,
    VerificationStatus,
)


class _CompletenessModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CompletenessRule(_CompletenessModel):
    """One deterministic documentation requirement over canonical clinical-event fields."""

    field: str = Field(min_length=1)
    satisfied_by_event_types: list[EventType] = Field(min_length=1)
    severity: Literal["blocking", "warning"]
    allowed_contexts: list[DocumentationContext] = Field(default_factory=list)
    allowed_polarities: list[Polarity] = Field(default_factory=list)
    allowed_temporal_statuses: list[TemporalStatus] = Field(default_factory=list)
    allowed_verification_statuses: list[VerificationStatus] = Field(default_factory=list)
    question_hint: str = Field(min_length=1)

    @model_validator(mode="after")
    def _selectors_are_unique(self) -> "CompletenessRule":
        selectors = (
            self.satisfied_by_event_types,
            self.allowed_contexts,
            self.allowed_polarities,
            self.allowed_temporal_statuses,
            self.allowed_verification_statuses,
        )
        if any(len(values) != len(set(values)) for values in selectors):
            raise ValueError("Completeness rule selectors must not contain duplicates")
        return self


class CompletenessTemplate(_CompletenessModel):
    template_id: str = Field(min_length=1)
    encounter_type: str = Field(min_length=1)
    rules: list[CompletenessRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _fields_are_unique(self) -> "CompletenessTemplate":
        fields = [rule.field for rule in self.rules]
        if len(fields) != len(set(fields)):
            raise ValueError("Completeness rules must use unique fields")
        return self


class MissingField(_CompletenessModel):
    field: str = Field(min_length=1)
    severity: Literal["blocking", "warning"]
    required_source: Literal["any", "doctor"]
    reason: str = Field(min_length=1)
    question_hint: str = Field(min_length=1)


MissingReason = Literal[
    "not_mentioned",
    "candidate_rejected",
    "source_mismatch",
    "insufficient_semantics",
]


class MissingFieldDiagnostic(_CompletenessModel):
    field: str = Field(min_length=1)
    reason: MissingReason
    related_issues: list[EventExtractionIssue] = Field(default_factory=list)


ReviewAction = Literal[
    "approve",
    "edit",
    "delete",
]

ClarificationAction = Literal[
    "provide_information",
    "provide_diagnosis",
    "confirm_undetermined",
]


class StructuredReviewQualifier(_CompletenessModel):
    type: QualifierType
    raw_value: str = Field(min_length=1)
    value: str | int | float
    unit: str | None = None


class StructuredEventReplacement(_CompletenessModel):
    """Clinician-authored structured event; no language interpretation is required."""

    event_type: EventType
    text: str = Field(min_length=1)
    polarity: Polarity
    temporal_status: TemporalStatus
    verification_status: VerificationStatus
    qualifiers: list[StructuredReviewQualifier] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_semantic_contract(self) -> "StructuredEventReplacement":
        is_condition = self.event_type == "condition"
        if is_condition and self.verification_status == "not_applicable":
            raise ValueError("condition replacement requires a diagnostic verification_status")
        if not is_condition and self.verification_status != "not_applicable":
            raise ValueError("non-condition replacement requires verification_status='not_applicable'")
        if self.verification_status == "confirmed" and self.polarity != "affirmed":
            raise ValueError("confirmed condition requires polarity='affirmed'")
        if self.verification_status == "working" and self.polarity not in {"affirmed", "uncertain"}:
            raise ValueError("working condition requires affirmed or uncertain polarity")
        if self.verification_status == "differential" and self.polarity != "uncertain":
            raise ValueError("differential condition requires polarity='uncertain'")
        if self.verification_status == "refuted" and self.polarity != "negated":
            raise ValueError("refuted condition requires polarity='negated'")
        return self


class ActionableReviewItem(_CompletenessModel):
    """A clinical ambiguity requiring an explicit clinician decision."""

    item_id: str = Field(min_length=1)
    review_key: str = Field(min_length=1)
    source_kind: Literal["event", "review_candidate", "unresolved_span"]
    event_id: str | None = None
    turn_index: int = Field(ge=0)
    quote: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    severity: Literal["blocking", "warning"]
    criticality: Literal["routine", "review_sensitive"]
    related_field: str | None = None
    allowed_actions: list[ReviewAction] = Field(min_length=1)
    issue_types: list[str] = Field(default_factory=list)
    message: str = Field(min_length=1)


class ActionableReviewDecision(_CompletenessModel):
    item_id: str = Field(min_length=1)
    action: ReviewAction
    replacement: StructuredEventReplacement | None = None

    @model_validator(mode="after")
    def _validate_replacement(self) -> "ActionableReviewDecision":
        if self.action == "edit" and self.replacement is None:
            raise ValueError("action='edit' requires replacement")
        if self.action != "edit" and self.replacement is not None:
            raise ValueError(f"action='{self.action}' must not include replacement")
        return self


class ActionableReviewRequest(_CompletenessModel):
    type: Literal["actionable_review_required"] = "actionable_review_required"
    workflow_run_id: str | None = None
    round: int = Field(ge=1)
    max_rounds: int = Field(ge=1)
    items: list[ActionableReviewItem] = Field(min_length=1)

    @model_validator(mode="after")
    def _items_are_unique_and_include_blocker(self) -> "ActionableReviewRequest":
        item_ids = [item.item_id for item in self.items]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("Actionable review request contains duplicate item_id")
        if not any(item.severity == "blocking" for item in self.items):
            raise ValueError("Actionable review request requires at least one blocking item")
        return self


class ActionableReviewResponse(_CompletenessModel):
    decisions: list[ActionableReviewDecision] = Field(min_length=1)

    @model_validator(mode="after")
    def _item_ids_are_unique(self) -> "ActionableReviewResponse":
        item_ids = [decision.item_id for decision in self.decisions]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("Actionable review response contains duplicate item_id")
        return self


class ActionableReviewHistoryEntry(_CompletenessModel):
    request: ActionableReviewRequest
    response: ActionableReviewResponse
    resolved_review_keys: list[str] = Field(min_length=1)
    result_event_ids: list[str] = Field(default_factory=list)


class EventCompletenessOutput(_CompletenessModel):
    missing_fields: list[MissingField] = Field(default_factory=list)
    actionable_review_items: list[ActionableReviewItem] = Field(default_factory=list)
    missing_field_diagnostics: list[MissingFieldDiagnostic] = Field(default_factory=list)
    has_blocking_missing_fields: bool
    has_blocking_review_items: bool
    ready_for_generation: bool
    schema_version: Literal["2.0"] = "2.0"

    @model_validator(mode="after")
    def _flags_are_consistent(self) -> "EventCompletenessOutput":
        missing_blocker = any(item.severity == "blocking" for item in self.missing_fields)
        review_blocker = any(item.severity == "blocking" for item in self.actionable_review_items)
        if self.has_blocking_missing_fields != missing_blocker:
            raise ValueError("has_blocking_missing_fields is inconsistent")
        if self.has_blocking_review_items != review_blocker:
            raise ValueError("has_blocking_review_items is inconsistent")
        if self.ready_for_generation != (not missing_blocker and not review_blocker):
            raise ValueError("ready_for_generation is inconsistent")
        return self


class ClarificationQuestion(_CompletenessModel):
    field: str = Field(min_length=1)
    question: str = Field(min_length=1)
    required_source: Literal["any", "doctor"] = "any"
    missing_reason: MissingReason = "not_mentioned"
    related_issues: list[EventExtractionIssue] = Field(default_factory=list)
    allowed_actions: list[ClarificationAction] = Field(
        default_factory=lambda: ["provide_information"],
        min_length=1,
    )

    @model_validator(mode="after")
    def _actions_are_unique(self) -> "ClarificationQuestion":
        if len(self.allowed_actions) != len(set(self.allowed_actions)):
            raise ValueError("Clarification question actions must be unique")
        return self


class ClarificationAnswer(_CompletenessModel):
    field: str = Field(min_length=1)
    speaker: Literal["patient", "doctor"]
    action: ClarificationAction = "provide_information"
    text: str | None = None

    @model_validator(mode="after")
    def _answer_matches_action(self) -> "ClarificationAnswer":
        diagnosis_actions = {"provide_diagnosis", "confirm_undetermined"}
        if self.action in diagnosis_actions and self.field != "assessment":
            raise ValueError(f"action='{self.action}' is only valid for field='assessment'")
        if self.action in diagnosis_actions and self.speaker != "doctor":
            raise ValueError(f"action='{self.action}' requires speaker='doctor'")
        if self.action == "confirm_undetermined":
            if self.text is not None:
                raise ValueError("action='confirm_undetermined' must not include text")
            return self
        if not self.text:
            raise ValueError(f"action='{self.action}' requires non-empty text")
        if "\n" in self.text or "\r" in self.text:
            raise ValueError("Clarification answer must contain exactly one speaker turn")
        if re.match(
            r"^(?:BN|BS|Bệnh\s+nhân|Bác\s+sĩ)\s*:",
            self.text,
            flags=re.IGNORECASE,
        ):
            raise ValueError("Clarification answer text must not contain a speaker prefix")
        return self


class ClarificationResponse(_CompletenessModel):
    answers: list[ClarificationAnswer] = Field(min_length=1)

    @model_validator(mode="after")
    def _fields_are_unique(self) -> "ClarificationResponse":
        fields = [answer.field for answer in self.answers]
        if len(fields) != len(set(fields)):
            raise ValueError("Clarification response must contain at most one answer per field")
        return self


class ClarificationRequest(_CompletenessModel):
    type: Literal["clarification_required"] = "clarification_required"
    workflow_run_id: str | None = None
    round: int = Field(ge=1)
    max_rounds: int = Field(ge=1)
    extraction_status: Literal["success", "degraded"]
    questions: list[ClarificationQuestion] = Field(min_length=1)


class ClarificationHistoryEntry(_CompletenessModel):
    request: ClarificationRequest
    response: ClarificationResponse
