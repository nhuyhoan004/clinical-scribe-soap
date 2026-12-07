from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

GuardrailReason = Literal[
    "out_of_scope",
    "diagnosis_or_treatment",
    "prompt_injection",
    "unsafe_request",
    "guardrail_unavailable",
    "output_not_grounded",
]


class GuardrailDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    reason_code: GuardrailReason | None = None
    source: Literal["rules", "classifier", "output_validator"] = "rules"

    @model_validator(mode="after")
    def reason_matches_decision(self) -> "GuardrailDecision":
        if self.allowed and self.reason_code is not None:
            raise ValueError("allowed decisions cannot have a reason_code")
        if not self.allowed and self.reason_code is None:
            raise ValueError("blocked decisions require a reason_code")
        return self


class PurposeClassifierOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal[
        "allowed",
        "out_of_scope",
        "diagnosis_or_treatment",
        "prompt_injection",
        "unsafe_request",
    ]


class GroundedSentence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    evidence_quotes: list[str] = Field(min_length=1, max_length=5)
    assessment_status: Literal["none", "doctor_recorded", "suspected"] = "none"


class GroundedChatOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sentences: list[GroundedSentence] = Field(min_length=1, max_length=12)


MissingClinicalField = Literal[
    "chief_complaint",
    "symptom_timeline",
    "symptom_severity",
    "vital_signs",
    "physical_exam",
    "allergies",
    "current_medications",
    "assessment",
    "plan",
]


class MissingDataOutput(BaseModel):
    """Constrained output for absence checks, which cannot cite absent evidence."""

    model_config = ConfigDict(extra="forbid")

    missing_fields: list[MissingClinicalField] = Field(max_length=9)
