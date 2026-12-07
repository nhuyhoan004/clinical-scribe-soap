from __future__ import annotations

import hashlib
import json
from pathlib import Path

from src.completeness.models import (
    ActionableReviewItem,
    ClarificationQuestion,
    CompletenessRule,
    CompletenessTemplate,
    EventCompletenessOutput,
    MissingField,
    MissingFieldDiagnostic,
    MissingReason,
    ReviewAction,
)
from src.extraction.event_models import (
    ClinicalEvent,
    ClinicalEventsOutput,
    EventExtractionIssue,
    ReviewCandidate,
    UnresolvedClinicalSpan,
)
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE, ReviewProfile, event_review_severity

DEFAULT_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "config" / "completeness" / "general_outpatient.json"

_ACTIONABLE_ISSUE_TYPES = frozenset(
    {
        "provenance_conflict",
        "assertion_conflict",
        "temporality_conflict",
        "semantic_contract_error",
        "safety_qualifier_missing",
    }
)


def load_completeness_template(path: str | Path = DEFAULT_TEMPLATE_PATH) -> CompletenessTemplate:
    template_path = Path(path)
    payload = json.loads(template_path.read_text(encoding="utf-8"))
    return CompletenessTemplate.model_validate(payload)


def check_completeness(
    events_output: ClinicalEventsOutput,
    template: CompletenessTemplate,
    *,
    profile: ReviewProfile = DEFAULT_REVIEW_PROFILE,
) -> EventCompletenessOutput:
    """Evaluate documentation completeness and review blockers on canonical events."""

    usable_events = [
        event for event in events_output.events if event.validation_status in {"accepted", "accepted_with_warning"}
    ]
    actionable_items = _build_actionable_review_items(events_output, profile=profile)
    missing_fields = [
        _missing_field(rule)
        for rule in template.rules
        if not any(_event_satisfies_rule(event, rule) for event in usable_events)
    ]
    diagnostics = [
        _diagnose_missing_field(
            field,
            actionable_items,
            events_output.issues,
            usable_events,
        )
        for field in missing_fields
    ]
    # A transcript that stops after S/O is still valid source material for a
    # partial draft. An accepted but undifferentiated clinician assessment is
    # also rendered into A, with an explicit confirmation warning. Unsafe
    # candidates remain blocked independently by actionable review items.
    diagnostic_by_field = {diagnostic.field: diagnostic for diagnostic in diagnostics}
    missing_fields = [
        field.model_copy(
            update={
                "reason": "Assessment đã được ghi nhận nhưng chưa đủ xác định; cần bác sĩ xác nhận trước khi sử dụng.",
                "question_hint": "Vui lòng xác nhận hoặc chỉnh sửa Assessment hiện tại.",
            }
        )
        if field.field == "assessment" and diagnostic_by_field[field.field].reason == "insufficient_semantics"
        else field
        for field in missing_fields
    ]
    has_blocking_missing = any(field.severity == "blocking" for field in missing_fields)
    has_blocking_review = any(item.severity == "blocking" for item in actionable_items)
    return EventCompletenessOutput(
        missing_fields=missing_fields,
        actionable_review_items=actionable_items,
        missing_field_diagnostics=diagnostics,
        has_blocking_missing_fields=has_blocking_missing,
        has_blocking_review_items=has_blocking_review,
        ready_for_generation=not has_blocking_missing and not has_blocking_review,
    )


def format_clarification_questions(
    completeness: EventCompletenessOutput,
) -> list[ClarificationQuestion]:
    """Format only missing blocking fields; review actions remain a separate core contract."""

    diagnostic_by_field = {diagnostic.field: diagnostic for diagnostic in completeness.missing_field_diagnostics}
    return [
        ClarificationQuestion(
            field=field.field,
            question=field.question_hint,
            required_source=field.required_source,
            allowed_actions=(
                ["provide_diagnosis", "confirm_undetermined"]
                if field.field == "assessment"
                else ["provide_information"]
            ),
            missing_reason=(
                diagnostic_by_field[field.field].reason if field.field in diagnostic_by_field else "not_mentioned"
            ),
            related_issues=(
                diagnostic_by_field[field.field].related_issues if field.field in diagnostic_by_field else []
            ),
        )
        for field in completeness.missing_fields
        if field.severity == "blocking"
    ]


def _event_satisfies_rule(event: ClinicalEvent, rule: CompletenessRule) -> bool:
    if event.event_type not in rule.satisfied_by_event_types:
        return False
    selectors = (
        (rule.allowed_contexts, event.documentation_context),
        (rule.allowed_polarities, event.polarity),
        (rule.allowed_temporal_statuses, event.temporal_status),
    )
    if not all(not allowed or value in allowed for allowed, value in selectors):
        return False
    if rule.allowed_verification_statuses and event.verification_status not in rule.allowed_verification_statuses:
        return _is_clinician_confirmed_undetermined(event, rule)
    return True


def _is_clinician_confirmed_undetermined(
    event: ClinicalEvent,
    rule: CompletenessRule,
) -> bool:
    attestation = event.clinician_attestation
    return bool(
        rule.field == "assessment"
        and event.event_type == "condition"
        and event.documentation_context == "clinician_assessment"
        and event.verification_status == "undifferentiated"
        and attestation is not None
        and attestation.action == "confirm_undetermined"
        and attestation.original_source_kind == "clarification"
    )


def _missing_field(rule: CompletenessRule) -> MissingField:
    doctor_only = bool(rule.allowed_contexts) and all(
        context in {"clinician_assessment", "clinician_plan", "clinician_observation"}
        for context in rule.allowed_contexts
    )
    return MissingField(
        field=rule.field,
        severity=rule.severity,
        required_source="doctor" if doctor_only else "any",
        reason=f"Không có sự kiện lâm sàng đã chấp nhận nào ghi nhận trường '{rule.field}'.",
        question_hint=rule.question_hint,
    )


def _build_actionable_review_items(
    output: ClinicalEventsOutput,
    *,
    profile: ReviewProfile = DEFAULT_REVIEW_PROFILE,
) -> list[ActionableReviewItem]:
    items: list[ActionableReviewItem] = []
    issues_by_event: dict[str, list[EventExtractionIssue]] = {}
    for issue in output.issues:
        if issue.event_id and issue.issue_type in _ACTIONABLE_ISSUE_TYPES:
            issues_by_event.setdefault(issue.event_id, []).append(issue)

    for event in output.events:
        if event.validation_status != "needs_review":
            continue
        issues = issues_by_event.get(event.event_id, [])
        issue_types = [issue.issue_type for issue in issues]
        severity = event_review_severity(event, issues, profile=profile)
        criticality = "review_sensitive" if severity == "blocking" else "routine"
        items.append(
            ActionableReviewItem(
                item_id=event.event_id,
                review_key=_review_key(
                    "event",
                    event.evidence[0].turn_index,
                    event.evidence[0].mention_quote,
                    event.event_type,
                    event.documentation_context,
                    event.polarity,
                    event.temporal_status,
                    event.verification_status,
                    ",".join(issue_types) or "needs_review",
                ),
                source_kind="event",
                event_id=event.event_id,
                turn_index=event.evidence[0].turn_index,
                quote=event.evidence[0].mention_quote,
                reason=issue_types[0] if issue_types else "needs_review",
                severity=severity,
                criticality=criticality,
                related_field=_related_field(event.event_type, event.temporal_status),
                allowed_actions=_actions_for_issues(event, issue_types),
                issue_types=issue_types,
                message=" ".join(issue.message for issue in issues)
                or "Event cần bác sĩ xác nhận, sửa hoặc xóa trước khi sử dụng.",
            )
        )

    items.extend(_review_candidate_item(candidate) for candidate in output.review_candidates)
    items.extend(_unresolved_item(span) for span in output.unresolved_spans if span.reason == "model_unresolved")
    return sorted(items, key=lambda item: (item.turn_index, item.item_id))


def _review_candidate_item(candidate: ReviewCandidate) -> ActionableReviewItem:
    severity = "blocking" if candidate.criticality == "review_sensitive" else "warning"
    return ActionableReviewItem(
        item_id=candidate.review_id,
        review_key=_review_key(
            "review_candidate",
            candidate.turn_index,
            candidate.evidence_quote,
            candidate.event_type,
            candidate.polarity,
            candidate.temporal_status,
            candidate.verification_status,
            candidate.reason,
        ),
        source_kind="review_candidate",
        turn_index=candidate.turn_index,
        quote=candidate.evidence_quote,
        reason=candidate.reason,
        severity=severity,
        criticality=candidate.criticality,
        related_field=_related_field(candidate.event_type, candidate.temporal_status),
        allowed_actions=(
            ["approve", "edit", "delete"] if _candidate_can_be_approved(candidate) else ["edit", "delete"]
        ),
        issue_types=[],
        message="Candidate không có evidence span đủ tin cậy; cần bác sĩ xác nhận, sửa hoặc xóa.",
    )


def _unresolved_item(span: UnresolvedClinicalSpan) -> ActionableReviewItem:
    review_key = _review_key(
        "unresolved_span",
        span.turn_index,
        span.quote,
        span.reason,
    )
    return ActionableReviewItem(
        item_id=review_key.replace("review_", "unr_", 1),
        review_key=review_key,
        source_kind="unresolved_span",
        turn_index=span.turn_index,
        quote=span.quote,
        reason=span.reason,
        severity="warning",
        criticality="routine",
        related_field=None,
        allowed_actions=["edit", "delete"],
        issue_types=["unresolved_clinical_quote"],
        message="Đoạn lâm sàng có thật nhưng chưa được phân loại chắc chắn.",
    )


def _review_key(*parts: object) -> str:
    normalized = "|".join(" ".join(str(part).casefold().split()) for part in parts)
    return "review_" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:20]


def _event_criticality(event: ClinicalEvent) -> str:
    if event.event_type in {"condition", "allergy"}:
        return "review_sensitive"
    if event.event_type == "medication" and event.temporal_status == "planned":
        return "review_sensitive"
    return "routine"


def _related_field(event_type: str, temporal_status: str) -> str | None:
    if event_type == "symptom":
        return "chief_complaint"
    if event_type == "condition":
        return "assessment"
    if event_type in {"investigation", "care_action"}:
        return "plan" if temporal_status == "planned" else None
    if event_type == "medication":
        return "plan" if temporal_status == "planned" else "medication"
    if event_type == "allergy":
        return "allergy"
    return None


def _actions_for_issues(
    event: ClinicalEvent,
    issue_types: list[str],
) -> list[ReviewAction]:
    if "safety_qualifier_missing" in issue_types:
        return ["edit", "delete"]
    if "provenance_conflict" in issue_types:
        if event.documentation_context == "patient_report" and _event_can_be_approved(event):
            return ["approve", "edit", "delete"]
        return ["edit", "delete"]
    return ["edit", "delete"]


def _event_can_be_approved(event: ClinicalEvent) -> bool:
    if event.event_type == "condition":
        return _diagnostic_semantics_are_valid(
            event.verification_status,
            event.polarity,
        )
    if event.event_type in {"investigation", "care_action"}:
        return event.temporal_status == "planned"
    if event.event_type == "medication" and event.temporal_status == "planned":
        return False
    return False


def _candidate_can_be_approved(candidate: ReviewCandidate) -> bool:
    if candidate.event_type == "condition":
        return _diagnostic_semantics_are_valid(
            candidate.verification_status,
            candidate.polarity,
        )
    if candidate.event_type == "medication" and candidate.temporal_status == "planned":
        return False
    return candidate.verification_status == "not_applicable"


def _diagnostic_semantics_are_valid(verification: str, polarity: str) -> bool:
    if verification in {"confirmed"}:
        return polarity == "affirmed"
    if verification == "working":
        return polarity in {"affirmed", "uncertain"}
    if verification == "differential":
        return polarity == "uncertain"
    if verification == "refuted":
        return polarity == "negated"
    if verification == "undifferentiated":
        return polarity in {"affirmed", "uncertain"}
    return False


def _diagnose_missing_field(
    field: MissingField,
    items: list[ActionableReviewItem],
    issues: list[EventExtractionIssue],
    usable_events: list[ClinicalEvent],
) -> MissingFieldDiagnostic:
    related_items = [item for item in items if item.related_field == field.field]
    related_event_ids = {item.event_id for item in related_items if item.event_id}
    related_issues = [issue for issue in issues if issue.event_id in related_event_ids]
    reason: MissingReason = "not_mentioned"
    if any(issue.issue_type == "provenance_conflict" for issue in related_issues):
        reason = "source_mismatch"
    elif any(issue.issue_type == "semantic_contract_error" for issue in related_issues):
        reason = "insufficient_semantics"
    elif _has_insufficient_semantics(field, usable_events):
        reason = "insufficient_semantics"
    elif related_items:
        reason = "candidate_rejected"
    return MissingFieldDiagnostic(
        field=field.field,
        reason=reason,
        related_issues=related_issues,
    )


def _has_insufficient_semantics(
    field: MissingField,
    events: list[ClinicalEvent],
) -> bool:
    if field.field != "assessment":
        return False
    return any(
        event.event_type == "condition" and event.documentation_context == "clinician_assessment" for event in events
    )


__all__ = [
    "DEFAULT_TEMPLATE_PATH",
    "check_completeness",
    "format_clarification_questions",
    "load_completeness_template",
]
