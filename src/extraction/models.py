from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FactCategory = Literal[
    "chief_complaint",
    "symptom",
    "duration",
    "past_medical_history",
    "medication",
    "allergy",
    "social_history",
    "vital_sign",
    "physical_exam",
    "assessment",
    "investigation",
    "lab_result",
    "plan",
    "other",
]

AssessmentType = Literal[
    "confirmed_diagnosis",
    "working_diagnosis",
    "differential",
    "undifferentiated",
]


class SourceSpan(BaseModel):
    """Half-open character offsets into the original transcript."""

    model_config = ConfigDict(extra="forbid")

    start: int = Field(ge=0, description="Inclusive character offset in the original transcript.")
    end: int = Field(ge=0, description="Exclusive character offset in the original transcript.")

    @model_validator(mode="after")
    def _end_must_follow_start(self) -> "SourceSpan":
        if self.end <= self.start:
            raise ValueError("source_span.end must be greater than source_span.start")
        return self


class _ResolvedModel(BaseModel):
    """Strict public contract for grounded facts."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FactEvidence(_ResolvedModel):
    """Transcript-grounded or explicit clinician-review provenance for a fact."""

    turn_index: int = Field(ge=0)
    quote: str = Field(min_length=1)
    source_span: SourceSpan | None = None
    provenance: Literal["transcript_span", "clinician_review"] = "transcript_span"
    review_key: str | None = None

    @model_validator(mode="after")
    def _validate_evidence_source(self) -> "FactEvidence":
        if self.provenance == "transcript_span":
            if self.source_span is None:
                raise ValueError("Transcript fact evidence requires source_span")
            if self.review_key is not None:
                raise ValueError("Transcript fact evidence must not include review_key")
        elif not self.review_key:
            raise ValueError("Clinician-review fact evidence requires review_key")
        return self


class ClinicalFact(_ResolvedModel):
    """Resolved semantic fact with strict raw-source evidence."""

    fact_id: str = Field(min_length=1)
    category: FactCategory
    concept: str = Field(min_length=1)
    text: str = Field(min_length=1)
    assertion: Literal["present", "negated", "uncertain", "unknown"]
    temporality: Literal["current", "past", "resolved", "planned", "unknown"]
    source_speaker: Literal["doctor", "patient"] | None = Field(
        default=None,
        description=(
            "Speaker of the grounded source turn. None is retained for backward compatibility "
            "with facts created before speaker provenance was persisted."
        ),
    )
    evidence: list[FactEvidence] = Field(min_length=1)
    assessment_type: AssessmentType | None = None
    review_status: Literal["accepted", "warning_review"] = "accepted"
    review_issue_types: list[str] = Field(default_factory=list)
    surface_locked: bool = False

    @model_validator(mode="after")
    def _validate_assessment_type(self) -> "ClinicalFact":
        if (
            self.category == "assessment"
            and self.assertion in {"present", "uncertain"}
            and self.assessment_type is None
        ):
            raise ValueError("Present or uncertain assessment facts require an assessment_type")
        if (
            self.category == "assessment"
            and self.assertion in {"negated", "unknown"}
            and self.assessment_type is not None
        ):
            raise ValueError("Negated or unknown assessment facts require assessment_type=None")
        if self.category != "assessment" and self.assessment_type is not None:
            raise ValueError("Non-assessment fact category must have assessment_type=None")
        return self


class ClinicalFactsOutput(_ResolvedModel):
    """Stable downstream projection derived from canonical clinical events."""

    facts: list[ClinicalFact] = Field(default_factory=list)
    status: Literal["success", "degraded", "failed"] = "success"

    @model_validator(mode="after")
    def _validate_unique_fact_ids(self) -> "ClinicalFactsOutput":
        fact_ids = [fact.fact_id for fact in self.facts]
        if len(fact_ids) != len(set(fact_ids)):
            raise ValueError("Duplicate fact_id found in clinical facts")
        return self
