from __future__ import annotations

from collections.abc import Mapping, Sequence

from src.extraction.models import ClinicalFact, ClinicalFactsOutput
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult
from src.transcript.models import TranscriptNormalizationResult

_ELIGIBLE_TYPES = {"confirmed_diagnosis", "working_diagnosis", "undifferentiated"}


def assess_icd_eligibility(
    facts: ClinicalFactsOutput | Sequence[ClinicalFact],
    normalization: TranscriptNormalizationResult | Mapping[str, object],
) -> ICDEligibilityOutput:
    """Evaluate resolved doctor Assessments without inferring diagnoses."""

    resolved_facts = facts.facts if isinstance(facts, ClinicalFactsOutput) else facts
    normalized = (
        normalization
        if isinstance(normalization, TranscriptNormalizationResult)
        else TranscriptNormalizationResult.model_validate(normalization)
    )
    assessments: list[ICDEligibilityResult] = []

    for fact in resolved_facts:
        if fact.category != "assessment" or not _is_doctor_sourced(fact, normalized):
            continue

        assessment_type = fact.assessment_type
        semantic_reason = _semantic_ineligibility_reason(fact)
        if assessment_type in _ELIGIBLE_TYPES and semantic_reason is None:
            assessments.append(
                ICDEligibilityResult(
                    status="eligible",
                    assessment_fact_id=fact.fact_id,
                    assessment_type=assessment_type,
                    query_concept=fact.concept,
                    warning=_eligibility_warning(assessment_type),
                    reason=(
                        "Assessment thuộc chẩn đoán xác định, đủ điều kiện tra cứu danh mục."
                        if assessment_type == "confirmed_diagnosis"
                        else ("Assessment đủ điều kiện tạo gợi ý ICD tạm thời; bác sĩ chọn hoặc bỏ mã khi duyệt note.")
                    ),
                )
            )
        else:
            assessments.append(
                ICDEligibilityResult(
                    status="not_codable",
                    assessment_fact_id=fact.fact_id,
                    assessment_type=assessment_type,
                    query_concept=fact.concept,
                    reason=(
                        semantic_reason
                        or (
                            "Assessment dạng chẩn đoán phân biệt không đủ điều kiện mã hóa."
                            if assessment_type == "differential"
                            else "Assessment không có loại chẩn đoán phù hợp nên không đủ điều kiện mã hóa."
                        )
                    ),
                )
            )

    if not assessments:
        return ICDEligibilityOutput(status="no_assessment")
    if any(item.status == "eligible" for item in assessments):
        return ICDEligibilityOutput(status="eligible", assessments=assessments)
    return ICDEligibilityOutput(status="not_codable", assessments=assessments)


def _eligibility_warning(assessment_type: str | None) -> str | None:
    if assessment_type == "working_diagnosis":
        return "Chẩn đoán làm việc chỉ là tạm thời; bác sĩ chọn hoặc bỏ mã ICD khi duyệt note."
    if assessment_type == "undifferentiated":
        return (
            "Assessment chưa xác định được giữ trong note; gợi ý ICD chỉ là tạm thời, "
            "bác sĩ chọn hoặc bỏ mã khi duyệt note."
        )
    return None


def _is_doctor_sourced(fact: ClinicalFact, normalization: TranscriptNormalizationResult) -> bool:
    return all(
        evidence.provenance == "clinician_review"
        or (
            0 <= evidence.turn_index < len(normalization.turns)
            and normalization.turns[evidence.turn_index].speaker == "doctor"
        )
        for evidence in fact.evidence
    )


def _semantic_ineligibility_reason(fact: ClinicalFact) -> str | None:
    if fact.temporality != "current":
        return f"Assessment có temporality='{fact.temporality}' nên không thể mã hóa cho lần khám hiện tại."
    if fact.assertion in {"negated", "unknown"}:
        return f"Assessment có assertion='{fact.assertion}' nên không đủ điều kiện mã hóa."
    if fact.assessment_type == "confirmed_diagnosis" and fact.assertion != "present":
        return f"Chẩn đoán xác nhận có assertion='{fact.assertion}' nên không đủ điều kiện mã hóa."
    if fact.assessment_type == "working_diagnosis" and fact.assertion not in {"present", "uncertain"}:
        return f"Chẩn đoán làm việc có assertion='{fact.assertion}' nên không đủ điều kiện mã hóa."
    if fact.assessment_type == "undifferentiated" and fact.assertion not in {"present", "uncertain"}:
        return f"Assessment chưa xác định có assertion='{fact.assertion}' nên không đủ điều kiện mã hóa."
    return None
