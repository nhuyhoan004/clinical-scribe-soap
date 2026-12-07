from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.extraction.models import SourceSpan

EventType = Literal[
    "symptom",
    "condition",
    "observation",
    "medication",
    "allergy",
    "investigation",
    "care_action",
    "history",
    "patient_belief",
]
DocumentationContext = Literal[
    "patient_report",
    "clinician_observation",
    "clinician_assessment",
    "clinician_plan",
]
Polarity = Literal["affirmed", "negated", "uncertain", "unknown"]
TemporalStatus = Literal["active", "historical", "resolved", "planned", "unknown"]
VerificationStatus = Literal[
    "confirmed",
    "working",
    "differential",
    "refuted",
    "undifferentiated",
    "not_applicable",
]
QualifierType = Literal[
    "duration",
    "onset",
    "severity",
    "acuity",
    "body_site",
    "laterality",
    "course",
    "value",
    "unit",
    "dose",
    "route",
    "frequency",
    "followup_interval",
]
ModifierType = Literal[
    "character",
    "trigger",
    "relieving_factor",
    "treatment_response",
]
ClaimResolution = Literal[
    "source_complete",
    "subject_completed",
    "same_turn_resolved",
    "cross_turn_resolved",
    "clinician_review",
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CandidateQualifier(_StrictModel):
    """A raw qualifier attached by the LLM to one atomic event."""

    kind: QualifierType
    quote: str = Field(min_length=1)
    # Internal v5 hydration coordinates.  The provider never emits these
    # fields; code parses qualifiers once inside the request-local source
    # slice and carries the exact turn-relative span into final grounding.
    source_start: int | None = Field(default=None, ge=0, exclude=True)
    source_end: int | None = Field(default=None, ge=0, exclude=True)

    @model_validator(mode="after")
    def validate_source_span_pair(self) -> CandidateQualifier:
        if (self.source_start is None) != (self.source_end is None):
            raise ValueError("Candidate qualifier source span requires both start and end")
        if self.source_start is not None and self.source_end <= self.source_start:
            raise ValueError("Candidate qualifier source span must be non-empty")
        return self


class CandidateAntecedent(_StrictModel):
    """Exact source pointers proposed for one bounded anaphora resolution."""

    anaphor_quote: str = Field(min_length=1)
    antecedent_turn_index: int = Field(ge=0)
    antecedent_quote: str = Field(min_length=1)


class CandidateClinicalEvent(_StrictModel):
    """Minimal provider-boundary event; code derives source role, IDs and offsets."""

    concept_quote: str = Field(
        min_length=1,
        description="Exact clinical core inside evidence_quote or claim_quote; never invent specificity.",
    )
    evidence_quote: str = Field(
        min_length=1,
        description="Shortest exact atomic assertion; retain negation and uncertainty cues.",
    )
    claim_quote: str = Field(
        min_length=1,
        description="Exact complete source clause with related numeric qualifiers.",
    )
    event_type: EventType
    polarity: Polarity
    temporal_status: TemporalStatus
    verification_status: VerificationStatus | None = Field(
        default=None,
        description="Condition assessment only; null for non-condition events.",
    )
    qualifiers: list[CandidateQualifier] = Field(default_factory=list)
    antecedent: CandidateAntecedent | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_test_payloads(cls, value):
        """Adapt 2.2 fixtures while the provider schema requires both new quotes."""

        if isinstance(value, dict) and value.get("evidence_quote"):
            additions = {}
            if not value.get("claim_quote"):
                additions["claim_quote"] = value["evidence_quote"]
            if not value.get("concept_quote"):
                additions["concept_quote"] = value["evidence_quote"]
            return {**value, **additions}
        return value


class CandidateTurnExtraction(_StrictModel):
    """One explicit extraction decision for every requested target turn."""

    turn_index: int = Field(ge=0)
    decision: Literal["facts", "no_fact", "unresolved"] = "no_fact"
    events: list[CandidateClinicalEvent] = Field(default_factory=list)
    unresolved_quotes: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _derive_decision_from_payload(cls, value):
        """Make the redundant coverage decision code-owned.

        The provider JSON schema cannot express the cross-field cardinality
        rules for ``decision``. Deriving it prevents one inconsistent label
        from invalidating an otherwise usable provider batch.
        """

        if isinstance(value, dict):
            if value.get("events"):
                decision = "facts"
            elif value.get("unresolved_quotes"):
                decision = "unresolved"
            else:
                decision = "no_fact"
            return {**value, "decision": decision}
        return value


class CandidateEventsLLMOutput(_StrictModel):
    turns: list[CandidateTurnExtraction] = Field(
        default_factory=list,
        description="Sparse facts/unresolved target records only; omit no_fact and context-only turns.",
    )

    @model_validator(mode="after")
    def reject_duplicate_turn_indices(self) -> CandidateEventsLLMOutput:
        indices = [turn.turn_index for turn in self.turns]
        if len(indices) != len(set(indices)):
            raise ValueError("Provider output contains duplicate turn_index values")
        return self


class EventEvidence(_StrictModel):
    evidence_type: Literal["transcript_span", "clinician_review"] = "transcript_span"
    source_id: str = Field(min_length=1)
    turn_index: int = Field(ge=0)
    mention_quote: str = Field(min_length=1)
    context_quote: str = Field(min_length=1)
    mention_span: SourceSpan | None = None
    context_span: SourceSpan | None = None
    review_key: str | None = None

    @model_validator(mode="after")
    def _validate_evidence_source(self) -> EventEvidence:
        if self.evidence_type == "transcript_span":
            if self.mention_span is None or self.context_span is None:
                raise ValueError("Transcript evidence requires mention_span and context_span")
            if self.review_key is not None:
                raise ValueError("Transcript evidence must not include review_key")
        elif not self.review_key:
            raise ValueError("Clinician-review evidence requires review_key")
        return self


class NormalizedQualifierValue(_StrictModel):
    value: str | int | float
    unit: str | None = None


class ClinicalQualifier(_StrictModel):
    qualifier_id: str = Field(min_length=1)
    type: QualifierType
    raw_value: str = Field(min_length=1)
    normalized: NormalizedQualifierValue | None = None
    source_span: SourceSpan | None = None
    source_type: Literal["transcript_span", "clinician_review"] = "transcript_span"
    normalization_status: Literal["success", "unsupported", "ambiguous"]

    @model_validator(mode="after")
    def _validate_qualifier_source(self) -> ClinicalQualifier:
        if self.source_type == "transcript_span" and self.source_span is None:
            raise ValueError("Transcript qualifier requires source_span")
        return self


class ProviderClinicalEvent(_StrictModel):
    """Small v5 wire contract: the model only locates and classifies a fact."""

    concept_quote: str = Field(min_length=1, description="Exact clinical core from the source turn.")
    evidence_quote: str = Field(
        min_length=1,
        description="Shortest exact atomic assertion, retaining negation or uncertainty.",
    )
    event_type: EventType
    polarity: Polarity

    @model_validator(mode="before")
    @classmethod
    def _discard_legacy_semantic_fields(cls, value):
        """Let old gateway fixtures exercise v5 while keeping its JSON schema small."""

        if not isinstance(value, dict):
            return value
        if {"id", "event_id", "fact_id"} & value.keys():
            # Provider-owned identity is never part of the v5 contract. Returning
            # the original payload lets extra="forbid" reject it loudly.
            return value
        evidence = value.get("evidence_quote") or value.get("claim_quote")
        concept = value.get("concept_quote") or evidence
        return {
            "concept_quote": concept,
            "evidence_quote": evidence,
            "event_type": value.get("event_type"),
            "polarity": value.get("polarity"),
        }


class ProviderTurnExtraction(_StrictModel):
    turn_index: int = Field(ge=0)
    events: list[ProviderClinicalEvent] = Field(default_factory=list)
    unresolved_quotes: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _discard_code_owned_decision(cls, value):
        if not isinstance(value, dict):
            return value
        return {
            "turn_index": value.get("turn_index"),
            "events": value.get("events", []),
            "unresolved_quotes": value.get("unresolved_quotes", []),
        }


class ProviderEventsLLMOutput(_StrictModel):
    """Small v5 wire response; no-fact target slices may be omitted."""

    turns: list[ProviderTurnExtraction] = Field(default_factory=list)


class ClinicalModifier(_StrictModel):
    modifier_id: str = Field(min_length=1)
    type: ModifierType
    raw_value: str = Field(min_length=1)
    source_span: SourceSpan | None = None
    source_type: Literal["transcript_span", "clinician_review"] = "transcript_span"
    normalization_status: Literal["success", "unsupported", "ambiguous"]

    @model_validator(mode="after")
    def _validate_modifier_source(self) -> ClinicalModifier:
        if self.source_type == "transcript_span" and self.source_span is None:
            raise ValueError("Transcript modifier requires source_span")
        return self


class ClinicianReviewAttestation(_StrictModel):
    review_key: str = Field(min_length=1)
    item_id: str = Field(min_length=1)
    action: Literal[
        "approve",
        "edit",
        "provide_diagnosis",
        "confirm_undetermined",
    ]
    original_source_kind: Literal[
        "event",
        "review_candidate",
        "unresolved_span",
        "clarification",
    ]


class ClinicalEvent(_StrictModel):
    event_id: str = Field(min_length=1)
    event_type: EventType
    documentation_context: DocumentationContext
    source_speaker: Literal["doctor", "patient"] | None = Field(
        default=None,
        description=(
            "Code-owned speaker provenance for the grounded source turn. "
            "None is accepted only for backward compatibility with stored events."
        ),
    )
    concept: str = Field(min_length=1)
    display_text: str = Field(min_length=1)
    polarity: Polarity
    temporal_status: TemporalStatus
    verification_status: VerificationStatus
    qualifiers: list[ClinicalQualifier] = Field(default_factory=list)
    modifiers: list[ClinicalModifier] = Field(default_factory=list)
    evidence: list[EventEvidence] = Field(min_length=1)
    validation_status: Literal["accepted", "accepted_with_warning", "needs_review"]
    claim_resolution: ClaimResolution = "source_complete"
    clinician_attestation: ClinicianReviewAttestation | None = None


class ReviewCandidate(_StrictModel):
    """Ungrounded candidate retained for explicit human verification instead of being dropped."""

    review_id: str = Field(min_length=1)
    turn_index: int = Field(ge=0)
    evidence_quote: str = Field(min_length=1)
    event_type: EventType
    polarity: Polarity
    temporal_status: TemporalStatus
    verification_status: VerificationStatus
    qualifiers: list[CandidateQualifier] = Field(default_factory=list)
    evidence_alignment: Literal["not_grounded", "ambiguous"]
    criticality: Literal["routine", "review_sensitive"]
    reason: Literal["evidence_not_located", "evidence_ambiguous"]
    suggested_action: Literal["verify_edit_or_delete"] = "verify_edit_or_delete"


class UnresolvedClinicalSpan(_StrictModel):
    source_id: str = Field(min_length=1)
    turn_index: int = Field(ge=0)
    quote: str = Field(min_length=1)
    source_span: SourceSpan
    reason: Literal["model_unresolved", "candidate_not_grounded", "semantic_conflict"]


class EventExtractionIssue(_StrictModel):
    event_index: int | None = Field(default=None, ge=0)
    turn_index: int | None = Field(default=None, ge=0)
    event_id: str | None = None
    raw_quote: str | None = None
    issue_type: Literal[
        "invalid_turn_id",
        "source_mismatch",
        "quote_not_found",
        "concept_quote_not_grounded",
        "ambiguous_quote",
        "qualifier_quote_not_found",
        "qualifier_scope_ambiguous",
        "invalid_qualifier_type",
        "semantic_contract_error",
        "provenance_conflict",
        "assertion_conflict",
        "temporality_conflict",
        "safety_qualifier_missing",
        "missing_turn_output",
        "uncovered_clinical_clause",
        "recovery_capacity_exceeded",
        "latency_budget_exceeded",
        "unresolved_clinical_quote",
        "normalized_quote_recovered",
        "turn_index_recovered",
        "patient_condition_reclassified",
        "non_atomic_event",
        "context_dependent_answer",
        "claim_quote_not_grounded",
        "claim_quote_incomplete",
        "antecedent_out_of_window",
        "antecedent_not_grounded",
        "antecedent_ambiguous",
        "antecedent_modifier_conflict",
        "antecedent_speaker_conflict",
        "antecedent_inferred",
        "invalid_qualifier_surface",
        "modifier_normalized",
        "surface_normalized",
        "modifier_not_grounded",
        "incomplete_claim",
        "non_clinical_fragment",
        "question_clause_filtered",
        "unexpected_context_turn_output",
        "duplicate_event",
        "llm_error",
        "structured_output_error",
    ]
    severity: Literal["warning", "critical"]
    message: str = Field(min_length=1)


class ClinicalTurnDecision(_StrictModel):
    turn_index: int = Field(ge=0)
    decision: Literal["facts", "no_fact", "unresolved"]


class ClinicalEventsOutput(_StrictModel):
    events: list[ClinicalEvent] = Field(default_factory=list)
    turn_decisions: list[ClinicalTurnDecision] = Field(default_factory=list)
    review_candidates: list[ReviewCandidate] = Field(default_factory=list)
    unresolved_spans: list[UnresolvedClinicalSpan] = Field(default_factory=list)
    status: Literal["success", "degraded", "failed"] = "success"
    issues: list[EventExtractionIssue] = Field(default_factory=list)
    schema_version: Literal["2.2", "2.3"] = "2.3"

    @model_validator(mode="after")
    def validate_unique_event_ids(self) -> ClinicalEventsOutput:
        event_ids = [event.event_id for event in self.events]
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("Duplicate event_id found in clinical events")
        turn_indices = [decision.turn_index for decision in self.turn_decisions]
        if len(turn_indices) != len(set(turn_indices)):
            raise ValueError("Duplicate turn_index found in clinical turn decisions")
        return self


__all__ = [
    "CandidateClinicalEvent",
    "CandidateAntecedent",
    "CandidateEventsLLMOutput",
    "CandidateQualifier",
    "CandidateTurnExtraction",
    "ProviderClinicalEvent",
    "ProviderEventsLLMOutput",
    "ProviderTurnExtraction",
    "ClinicalEvent",
    "ClinicalEventsOutput",
    "ClinicalModifier",
    "ClinicalQualifier",
    "ClinicalTurnDecision",
    "ClaimResolution",
    "ClinicianReviewAttestation",
    "DocumentationContext",
    "EventEvidence",
    "EventExtractionIssue",
    "EventType",
    "NormalizedQualifierValue",
    "ModifierType",
    "Polarity",
    "QualifierType",
    "ReviewCandidate",
    "TemporalStatus",
    "UnresolvedClinicalSpan",
    "VerificationStatus",
]
