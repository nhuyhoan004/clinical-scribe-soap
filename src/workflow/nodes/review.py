from __future__ import annotations

from src.completeness.models import ActionableReviewItem, MissingField
from src.extraction.event_models import EventExtractionIssue, ReviewCandidate
from src.extraction.models import ClinicalFactsOutput
from src.icd.models import (
    ICDEligibilityOutput,
    ICDRetrievalMetadata,
    ICDSuggestion,
)
from src.soap.models import SOAPOutput
from src.workflow.review import ReviewPackage, ReviewWarning
from src.workflow.state import ClinicalNoteState


def _facts_from_state(value: object) -> ClinicalFactsOutput | None:
    if isinstance(value, ClinicalFactsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalFactsOutput.model_validate(value)
    return None


def _soap_from_state(value: object) -> SOAPOutput | None:
    if isinstance(value, SOAPOutput):
        return value
    if isinstance(value, dict):
        return SOAPOutput.model_validate(value)
    return None


def _eligibility_from_state(value: object) -> ICDEligibilityOutput | None:
    if isinstance(value, ICDEligibilityOutput):
        return value
    if isinstance(value, dict):
        return ICDEligibilityOutput.model_validate(value)
    return None


def _issues_from_state(values: object) -> list[EventExtractionIssue]:
    if not isinstance(values, list):
        return []
    return [
        value if isinstance(value, EventExtractionIssue) else EventExtractionIssue.model_validate(value)
        for value in values
    ]


def _review_candidates_from_state(value: object) -> list[ReviewCandidate]:
    if not isinstance(value, list):
        return []
    return [item if isinstance(item, ReviewCandidate) else ReviewCandidate.model_validate(item) for item in value]


def _missing_fields_from_state(values: object) -> list[MissingField]:
    if not isinstance(values, list):
        return []
    return [value if isinstance(value, MissingField) else MissingField.model_validate(value) for value in values]


def _actionable_items_from_state(values: object) -> list[ActionableReviewItem]:
    if not isinstance(values, list):
        return []
    return [
        value if isinstance(value, ActionableReviewItem) else ActionableReviewItem.model_validate(value)
        for value in values
    ]


def _suggestions_from_state(values: object) -> list[ICDSuggestion]:
    if not isinstance(values, list):
        return []
    return [value if isinstance(value, ICDSuggestion) else ICDSuggestion.model_validate(value) for value in values]


def _metadata_from_state(value: object) -> ICDRetrievalMetadata | None:
    if isinstance(value, ICDRetrievalMetadata):
        return value
    if isinstance(value, dict):
        return ICDRetrievalMetadata.model_validate(value)
    return None


def _build_review_warnings(
    facts: ClinicalFactsOutput,
    issues: list[EventExtractionIssue],
    missing_fields: list[MissingField],
    eligibility: ICDEligibilityOutput,
    retrieval_status: str,
    metadata: ICDRetrievalMetadata | None,
) -> list[ReviewWarning]:
    warnings: list[ReviewWarning] = []

    if facts.status == "degraded":
        issues_by_type: dict[str, list[EventExtractionIssue]] = {}
        for issue in issues:
            issues_by_type.setdefault(issue.issue_type, []).append(issue)
        for issue_type in sorted(issues_by_type):
            grouped_issues = issues_by_type[issue_type]
            example = grouped_issues[0]
            count_prefix = f"{len(grouped_issues)} vấn đề cùng loại. " if len(grouped_issues) > 1 else ""
            warnings.append(
                ReviewWarning(
                    code="extraction_degraded",
                    message=(f"Chất lượng trích xuất suy giảm [{issue_type}]: {count_prefix}{example.message}"),
                )
            )

    for field in missing_fields:
        if field.severity == "warning":
            warnings.append(
                ReviewWarning(
                    code="missing_field_warning",
                    field=field.field,
                    message=field.reason,
                )
            )

    for assessment in eligibility.assessments:
        if assessment.assessment_type in {"working_diagnosis", "undifferentiated"}:
            code = (
                "working_diagnosis_provisional"
                if assessment.assessment_type == "working_diagnosis"
                else "undifferentiated_assessment_provisional"
            )
            warnings.append(
                ReviewWarning(
                    code=code,
                    assessment_fact_id=assessment.assessment_fact_id,
                    message=assessment.warning
                    or "Gợi ý ICD cho Assessment này chỉ là tạm thời; bác sĩ chọn hoặc bỏ mã khi duyệt note.",
                )
            )

    if retrieval_status == "degraded":
        warnings.append(
            ReviewWarning(
                code="icd_retrieval_degraded",
                message=(
                    "ICD đang chạy lexical-only hoặc exact catalog vì dense retrieval không khả dụng. "
                    "Kết quả chỉ hỗ trợ rà soát và chỉ được lưu vào note nếu bác sĩ chọn."
                ),
            )
        )
    elif retrieval_status == "unavailable":
        warnings.append(
            ReviewWarning(
                code="icd_retrieval_unavailable",
                message="Không tạo gợi ý ICD vì không có tín hiệu retrieval đủ an toàn.",
            )
        )
    elif retrieval_status == "failed":
        warnings.append(
            ReviewWarning(
                code="icd_retrieval_failed",
                message=("Không có khuyến nghị ICD do lỗi kỹ thuật khi tra cứu."),
            )
        )
    elif retrieval_status == "abstained":
        warnings.append(
            ReviewWarning(
                code="icd_retrieval_abstained",
                message=("Không tạo gợi ý ICD nào vì không có ứng viên an toàn dựa trên danh mục."),
            )
        )
    elif retrieval_status == "not_run" and eligibility.status in {"no_assessment", "not_codable"}:
        warnings.append(
            ReviewWarning(
                code="icd_not_suggested",
                message=(
                    "Hệ thống chủ động không tạo gợi ý ICD vì không có Assessment đã kiểm chứng của bác sĩ đủ điều kiện mã hóa."
                    if eligibility.status == "not_codable"
                    else "Hệ thống chủ động không tạo gợi ý ICD vì không có Assessment đã kiểm chứng của bác sĩ."
                ),
            )
        )

    return warnings


async def build_review_package_node(state: ClinicalNoteState) -> dict:
    """Build the deterministic final review boundary from existing outputs only."""

    facts = _facts_from_state(state.get("clinical_facts"))
    soap_output = _soap_from_state(state.get("soap_output"))
    eligibility = _eligibility_from_state(state.get("icd_eligibility"))
    if facts is None or soap_output is None or eligibility is None:
        raise ValueError("Không thể tạo gói review khi thiếu kết quả fact, SOAP hoặc ICD eligibility cuối cùng.")

    issues = _issues_from_state(state.get("event_extraction_issues", []))
    events_output = state.get("clinical_events")
    if hasattr(events_output, "review_candidates"):
        review_candidates = list(events_output.review_candidates)
    elif isinstance(events_output, dict):
        review_candidates = _review_candidates_from_state(events_output.get("review_candidates", []))
    else:
        review_candidates = []
    missing_fields = _missing_fields_from_state(state.get("missing_fields", []))
    actionable_review_items = _actionable_items_from_state(state.get("actionable_review_items", []))
    suggestions = _suggestions_from_state(state.get("icd_suggestions", []))
    metadata = _metadata_from_state(state.get("icd_retrieval_metadata"))
    retrieval_status = state.get("icd_retrieval_status", "not_run")
    package = ReviewPackage(
        workflow_run_id=state.get("workflow_run_id"),
        clinical_fact_ids=[fact.fact_id for fact in facts.facts],
        extraction_status=facts.status,
        event_extraction_issues=issues,
        review_candidates=review_candidates,
        actionable_review_items=actionable_review_items,
        # Legacy field name retained for serialized compatibility. Draft-first
        # generation persists every missing-field severity into the checklist.
        missing_field_warnings=missing_fields,
        soap_output=soap_output,
        icd_eligibility=eligibility,
        icd_suggestions=suggestions,
        icd_retrieval_status=retrieval_status,
        icd_retrieval_metadata=metadata,
        review_warnings=_build_review_warnings(
            facts,
            issues,
            missing_fields,
            eligibility,
            retrieval_status,
            metadata,
        ),
    )
    return {
        "review_package": package,
        "workflow_status": "pending_review",
    }


__all__ = ["build_review_package_node"]
