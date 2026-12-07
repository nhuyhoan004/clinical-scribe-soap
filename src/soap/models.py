from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _SOAPModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


SOAPSectionName = Literal["subjective", "objective", "assessment", "plan"]

SOAPSubsectionName = Literal[
    "chief_complaint",
    "history_of_present_illness",
    "past_medical_history",
    "medications",
    "allergies",
    "social_history",
    "review_of_systems",
    "vital_signs",
    "physical_exam",
    "results",
    "clinical_assessment",
    "treatment",
    "additional_testing",
    "follow_up",
    "general",
]


class SOAPSectionItem(_SOAPModel):
    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(min_length=1)
    subsection: SOAPSubsectionName | None = None

    @model_validator(mode="after")
    def _fact_ids_are_unique(self) -> "SOAPSectionItem":
        if len(self.fact_ids) != len(set(self.fact_ids)):
            raise ValueError("SOAP item fact_ids must be unique")
        return self


class SOAPSectionStatus(_SOAPModel):
    status: Literal["complete", "partial", "warning"] = "complete"
    excluded_event_ids: list[str] = Field(default_factory=list)
    warning_event_ids: list[str] = Field(default_factory=list)


class SOAPRenderOutput(_SOAPModel):
    """Grounded four-section provider contract and public SOAP shape."""

    subjective: list[SOAPSectionItem]
    objective: list[SOAPSectionItem]
    assessment: list[SOAPSectionItem]
    plan: list[SOAPSectionItem]


class SOAPNarrativeRenderOutput(_SOAPModel):
    """Legacy S/O-only provider shape retained for compatibility.

    Production rendering uses :class:`SOAPRenderOutput` so A/P can be rendered
    under the same fact-id and safety validation as S/O.
    """

    subjective: list[SOAPSectionItem]
    objective: list[SOAPSectionItem]


class SOAPRenderContext(_SOAPModel):
    """Non-identifying encounter context used only for template/example selection."""

    age_bucket: Literal["pediatric", "adult", "older_adult", "unknown"] = "unknown"
    gender: Literal["male", "female", "other", "unknown"] = "unknown"
    encounter_type: str | None = Field(default=None, max_length=100)
    exclude_case_id: str | None = Field(default=None, max_length=100)


class SOAPOutput(SOAPRenderOutput):
    subjective: list[SOAPSectionItem]
    objective: list[SOAPSectionItem]
    assessment: list[SOAPSectionItem]
    plan: list[SOAPSectionItem]
    disclaimer: str = Field(min_length=1)
    template_id: str = "general_internal_medicine"
    template_version: str = "2.0.0"
    generation_mode: Literal["llm_rendered", "deterministic", "deterministic_fallback"] = "deterministic"
    few_shot_example_ids: list[str] = Field(default_factory=list)
    retrieval_mode: str = "not_run"
    render_warnings: list[str] = Field(default_factory=list)
    section_status: dict[SOAPSectionName, SOAPSectionStatus] = Field(
        default_factory=lambda: {
            section: SOAPSectionStatus() for section in ("subjective", "objective", "assessment", "plan")
        }
    )
