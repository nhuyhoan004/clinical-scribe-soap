from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.extraction.models import AssessmentType

ICDEligibilityStatus = Literal["eligible", "not_codable", "no_assessment"]
ICDRetrievalStatus = Literal["not_run", "matched", "abstained", "degraded", "unavailable", "failed"]
ICDRetrievalMode = Literal["hybrid", "trusted_lexical_exact", "lexical_only", "none"]
ICDReliability = Literal["standard", "trusted_exact", "review_only"]
ScoreKind = Literal["rrf", "lexical", "dense", "reranked"]
HitScoreKind = Literal["rrf", "lexical", "dense", "reranked"]
ICDWarningCode = Literal[
    "working_diagnosis_provisional",
    "undifferentiated_assessment_provisional",
    "discouraged_as_primary",
    "requires_more_specific_code",
    "demographic_confirmation_required",
    "coding_instruction_review_required",
]
ICDModifierCategory = Literal[
    "type",
    "acuity",
    "severity",
    "complication",
    "absence_of_complication",
    "anatomical_site",
    "laterality",
    "organism",
    "cause",
    "pregnancy",
    "neonatal",
]
ICDQueryStrategy = Literal["concept_only", "deterministic_context", "llm_fallback"]


class _ICDModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ICDEligibilityResult(_ICDModel):
    status: ICDEligibilityStatus
    assessment_fact_id: str | None = None
    assessment_type: AssessmentType | None = None
    query_concept: str | None = None
    warning: str | None = None
    reason: str = Field(min_length=1)


class ICDEligibilityOutput(_ICDModel):
    status: ICDEligibilityStatus
    assessments: list[ICDEligibilityResult] = Field(default_factory=list)


class ICDWarning(_ICDModel):
    code: ICDWarningCode
    message: str = Field(min_length=1)


class ICDSafetyFlags(_ICDModel):
    mortality_only: bool = False
    not_allowed_as_primary: bool = False
    discouraged_as_primary: bool = False
    requires_more_specific_code: bool = False
    female_specific: bool = False
    male_specific: bool = False


class ICDValidatedModifier(_ICDModel):
    category: ICDModifierCategory
    quote: str = Field(min_length=1)


class ICDRetrievalQuery(_ICDModel):
    assessment_fact_id: str = Field(min_length=1)
    concept: str = Field(min_length=1)
    scoped_context: str = Field(min_length=1)
    validated_modifiers: list[ICDValidatedModifier] = Field(default_factory=list)
    lexical_text: str = Field(min_length=1)
    dense_text: str = Field(min_length=1)
    rerank_text: str = Field(min_length=1)
    strategy: ICDQueryStrategy


class ICDSuggestion(_ICDModel):
    record_id: str = Field(min_length=1)
    code: str = Field(min_length=1)
    title: str = Field(min_length=1)
    retrieval_score: float = Field(ge=0.0)
    score_kind: ScoreKind
    rank: int = Field(ge=1)
    assessment_fact_id: str = Field(min_length=1)
    retriever: str = Field(min_length=1)
    warnings: list[ICDWarning] = Field(default_factory=list)
    safety_flags: ICDSafetyFlags = Field(default_factory=ICDSafetyFlags)
    provisional: bool = False
    retrieval_mode: ICDRetrievalMode = "hybrid"
    reliability: ICDReliability = "standard"
    # Legacy API/DB compatibility flag. In the current workflow this means an
    # AI suggestion needs an explicit accept/reject decision; there is no
    # separate confirmation step.
    requires_manual_confirmation: bool = True


class ICDRetrievalMetadata(_ICDModel):
    requested_retriever: str = Field(min_length=1)
    effective_retriever: str = Field(min_length=1)
    dense_backend: str = Field(min_length=1)
    catalog_id: str = Field(default="ICD-10-VI", min_length=1)
    catalog_record_count: int = Field(default=0, ge=0)
    error: str | None = None
    abstention_reason: str | None = None
    normalized_queries: dict[str, str] = Field(default_factory=dict)
    query_strategy_by_assessment: dict[str, ICDQueryStrategy] = Field(default_factory=dict)
    query_components_by_assessment: dict[str, ICDRetrievalQuery] = Field(default_factory=dict)
    abstention_reasons_by_assessment: dict[str, str] = Field(default_factory=dict)
    retrieved_codes_by_assessment: dict[str, list[str]] = Field(default_factory=dict)
    reranked_codes_by_assessment: dict[str, list[str]] = Field(default_factory=dict)
    llm_query_fallback_used: bool = False
    llm_query_fallback_error: str | None = None
    dense_model_identifier: str | None = None
    dense_view_schema_version: str | None = None
    retrieval_mode: ICDRetrievalMode = "none"
    suggestions_available: bool = False
    requires_review: bool = True
    automation_eligible: bool = False


class ICDRetrievalOutput(_ICDModel):
    status: ICDRetrievalStatus
    suggestions: list[ICDSuggestion] = Field(default_factory=list)
    metadata: ICDRetrievalMetadata


class ICDRecord(_ICDModel):
    record_id: str = Field(min_length=1)
    record_type: Literal["three_character_group", "detailed_code"]
    code: str = Field(min_length=1)
    code_normalized: str = Field(min_length=1)
    name_vi: str = Field(min_length=1)
    name_en: str = ""
    additional_coding_guidance_vi: str | None = None
    additional_coding_guidance_en: str | None = None
    parent_code: str | None = None
    parent_name_vi: str = ""
    block_name_vi: str = ""
    chapter_number: str = ""
    chapter_name_vi: str = ""
    block_code_range: str = ""
    level: int = Field(ge=1)
    not_allowed_as_primary: bool | None = False
    discouraged_as_primary: bool | None = False
    requires_more_specific_code: bool | None = False
    mortality_only: bool | None = False
    female_specific: bool | None = False
    male_specific: bool | None = False
    search_text: str = ""
    aliases_vi: list[str] = Field(default_factory=list)
    positive_guidance_terms: list[str] = Field(default_factory=list)
    exclusion_terms: list[str] = Field(default_factory=list)
    coding_instructions: list[str] = Field(default_factory=list)
    neutral_guidance: list[str] = Field(default_factory=list)
    lexical_text: str = ""
    dense_text: str = ""


class RetrievalHit(_ICDModel):
    record: ICDRecord
    retrieval_score: float
    score_kind: HitScoreKind
    matched_step: str = Field(min_length=1)
    lexical_rank: int | None = Field(default=None, ge=1)
    dense_rank: int | None = Field(default=None, ge=1)
    dense_score: float | None = None
    fused_rrf_score: float | None = Field(default=None, ge=0.0)
    base_retrieval_score: float | None = None
    rerank_score: float | None = Field(default=None, ge=0.0)
