from __future__ import annotations

import hashlib

from pydantic import ValidationError

from src.completeness.models import (
    ActionableReviewDecision,
    ActionableReviewHistoryEntry,
    ActionableReviewItem,
    ActionableReviewRequest,
    ActionableReviewResponse,
    EventCompletenessOutput,
    StructuredEventReplacement,
)
from src.extraction.event_models import (
    ClinicalEvent,
    ClinicalEventsOutput,
    ClinicalQualifier,
    ClinicianReviewAttestation,
    EventEvidence,
    NormalizedQualifierValue,
    ReviewCandidate,
)
from src.workflow.state import ClinicalNoteState


def _review_items_from_state(state: ClinicalNoteState) -> list[ActionableReviewItem]:
    return [
        item if isinstance(item, ActionableReviewItem) else ActionableReviewItem.model_validate(item)
        for item in state.get("actionable_review_items", [])
    ]


def _events_from_state(state: ClinicalNoteState) -> ClinicalEventsOutput:
    raw = state.get("clinical_events")
    if isinstance(raw, ClinicalEventsOutput):
        return raw
    if isinstance(raw, dict):
        return ClinicalEventsOutput.model_validate(raw)
    raise ValueError("Actionable review requires ClinicalEventsOutput.")


def _completeness_from_state(state: ClinicalNoteState) -> EventCompletenessOutput:
    raw = state.get("completeness_output")
    if isinstance(raw, EventCompletenessOutput):
        return raw
    if isinstance(raw, dict):
        return EventCompletenessOutput.model_validate(raw)
    raise ValueError("Actionable review requires EventCompletenessOutput.")


def build_actionable_review_request(state: ClinicalNoteState) -> ActionableReviewRequest:
    items = _review_items_from_state(state)
    if not any(item.severity == "blocking" for item in items):
        raise ValueError("Không thể yêu cầu review khi không có actionable item blocking.")
    if state.get("extraction_status") not in {"success", "degraded"}:
        raise ValueError("Chỉ có thể review sau một lần trích xuất còn sử dụng được.")
    return ActionableReviewRequest(
        workflow_run_id=state.get("workflow_run_id"),
        round=state.get("actionable_review_round", 0) + 1,
        max_rounds=state.get("max_actionable_review_rounds", 2),
        items=items,
    )


def apply_actionable_review_response(
    state: ClinicalNoteState,
    request: ActionableReviewRequest,
    raw_response: object,
) -> dict:
    """Apply approve/edit/delete deterministically; this function never calls an LLM."""

    try:
        response = (
            raw_response
            if isinstance(raw_response, ActionableReviewResponse)
            else ActionableReviewResponse.model_validate(raw_response)
        )
    except ValidationError as exc:
        raise ValueError(f"Phản hồi actionable review không đúng schema: {exc}") from exc

    item_by_id = {item.item_id: item for item in request.items}
    decision_by_id = {decision.item_id: decision for decision in response.decisions}
    unknown_ids = sorted(set(decision_by_id) - set(item_by_id))
    if unknown_ids:
        raise ValueError(f"Phản hồi chứa item_id không được yêu cầu: {unknown_ids}")
    missing_blockers = sorted(
        item.item_id for item in request.items if item.severity == "blocking" and item.item_id not in decision_by_id
    )
    if missing_blockers:
        raise ValueError(f"Chưa có quyết định cho actionable item blocking: {missing_blockers}")

    events_output = _events_from_state(state)
    _completeness_from_state(state)
    events = list(events_output.events)
    candidates = list(events_output.review_candidates)
    unresolved = list(events_output.unresolved_spans)
    issues = list(events_output.issues)
    result_event_ids: list[str] = []
    resolved_keys: list[str] = []

    for decision in response.decisions:
        item = item_by_id[decision.item_id]
        if decision.action not in item.allowed_actions:
            raise ValueError(f"action='{decision.action}' không được phép cho item_id='{item.item_id}'")
        source_event = next(
            (event for event in events if event.event_id == item.event_id),
            None,
        )
        source_candidate = next(
            (candidate for candidate in candidates if candidate.review_id == item.item_id),
            None,
        )
        if item.source_kind == "event" and source_event is None:
            raise ValueError(f"Không tìm thấy source event cho item_id='{item.item_id}'")
        if item.source_kind == "review_candidate" and source_candidate is None:
            raise ValueError(f"Không tìm thấy review candidate cho item_id='{item.item_id}'")

        events = [event for event in events if event.event_id != item.event_id]
        candidates = [candidate for candidate in candidates if candidate.review_id != item.item_id]
        unresolved = [
            span
            for span in unresolved
            if not (span.turn_index == item.turn_index and span.quote == item.quote)
            and not (
                span.reason == "semantic_conflict"
                and source_event is not None
                and span.turn_index == source_event.evidence[0].turn_index
                and span.quote == source_event.evidence[0].mention_quote
            )
        ]
        issues = [
            issue
            for issue in issues
            if issue.event_id != item.event_id
            and not (issue.event_id is None and issue.turn_index == item.turn_index and issue.raw_quote == item.quote)
        ]

        reviewed_event = _reviewed_event(
            item,
            decision,
            source_event,
            source_candidate,
        )
        if reviewed_event is not None:
            events.append(reviewed_event)
            result_event_ids.append(reviewed_event.event_id)
        resolved_keys.append(item.review_key)

    status = (
        "degraded"
        if issues or candidates or unresolved or any(event.validation_status == "needs_review" for event in events)
        else "success"
    )
    reviewed_output = ClinicalEventsOutput(
        events=sorted(events, key=_event_sort_key),
        review_candidates=candidates,
        unresolved_spans=unresolved,
        status=status,
        issues=issues,
    )
    history = [
        item if isinstance(item, ActionableReviewHistoryEntry) else ActionableReviewHistoryEntry.model_validate(item)
        for item in state.get("actionable_review_history", [])
    ]
    history.append(
        ActionableReviewHistoryEntry(
            request=request,
            response=response,
            resolved_review_keys=resolved_keys,
            result_event_ids=result_event_ids,
        )
    )
    prior_keys = list(state.get("resolved_actionable_review_keys", []))
    return {
        "clinical_events": reviewed_output,
        # The graph routes the revised canonical events exactly once after the
        # interrupt resumes.  Do not build a second, potentially stale view here.
        "clinical_facts": None,
        "event_extraction_issues": reviewed_output.issues,
        "extraction_status": reviewed_output.status,
        "actionable_review_round": request.round,
        "actionable_review_history": history,
        "resolved_actionable_review_keys": list(dict.fromkeys([*prior_keys, *resolved_keys])),
        "workflow_status": "processing",
    }


def _reviewed_event(
    item: ActionableReviewItem,
    decision: ActionableReviewDecision,
    source_event: ClinicalEvent | None,
    source_candidate: ReviewCandidate | None,
) -> ClinicalEvent | None:
    if decision.action == "delete":
        return None
    replacement = (
        decision.replacement if decision.action == "edit" else _replacement_for_approval(source_event, source_candidate)
    )
    if replacement is None:
        raise ValueError(f"Không thể approve item_id='{item.item_id}' mà không có semantic source.")

    context = _documentation_context(replacement)
    review_evidence = EventEvidence(
        evidence_type="clinician_review",
        source_id=f"clinician_review:{item.review_key}",
        turn_index=item.turn_index,
        mention_quote=replacement.text,
        context_quote=replacement.text,
        review_key=item.review_key,
    )
    original_evidence = list(source_event.evidence) if source_event is not None else []
    qualifiers = (
        list(source_event.qualifiers)
        if decision.action == "approve" and source_event is not None
        else _review_qualifiers(item.review_key, replacement)
    )
    event_id = _reviewed_event_id(item.review_key, decision.action, replacement)
    return ClinicalEvent(
        event_id=event_id,
        event_type=replacement.event_type,
        documentation_context=context,
        source_speaker=(
            source_event.source_speaker if decision.action == "approve" and source_event is not None else "doctor"
        ),
        concept=replacement.text,
        display_text=replacement.text,
        polarity=replacement.polarity,
        temporal_status=replacement.temporal_status,
        verification_status=replacement.verification_status,
        qualifiers=qualifiers,
        evidence=[review_evidence, *original_evidence],
        validation_status="accepted",
        claim_resolution="clinician_review",
        clinician_attestation=ClinicianReviewAttestation(
            review_key=item.review_key,
            item_id=item.item_id,
            action=decision.action,
            original_source_kind=item.source_kind,
        ),
    )


def _replacement_for_approval(
    event: ClinicalEvent | None,
    candidate: ReviewCandidate | None,
) -> StructuredEventReplacement | None:
    if event is not None:
        return StructuredEventReplacement(
            event_type=event.event_type,
            text=event.display_text,
            polarity=event.polarity,
            temporal_status=event.temporal_status,
            verification_status=event.verification_status,
            qualifiers=[],
        )
    if candidate is not None:
        return StructuredEventReplacement(
            event_type=candidate.event_type,
            text=candidate.evidence_quote,
            polarity=candidate.polarity,
            temporal_status=candidate.temporal_status,
            verification_status=candidate.verification_status,
            qualifiers=[],
        )
    return None


def _documentation_context(replacement: StructuredEventReplacement) -> str:
    if replacement.event_type == "patient_belief":
        return "patient_report"
    if replacement.event_type == "condition":
        return "clinician_assessment"
    if replacement.event_type in {"investigation", "care_action"}:
        return "clinician_plan" if replacement.temporal_status == "planned" else "clinician_observation"
    if replacement.event_type == "medication" and replacement.temporal_status == "planned":
        return "clinician_plan"
    return "clinician_observation"


def _review_qualifiers(
    review_key: str,
    replacement: StructuredEventReplacement,
) -> list[ClinicalQualifier]:
    return [
        ClinicalQualifier(
            qualifier_id="qlf_reviewed_"
            + hashlib.sha256(f"{review_key}|{index}|{qualifier.type}|{qualifier.raw_value}".encode()).hexdigest()[:16],
            type=qualifier.type,
            raw_value=qualifier.raw_value,
            normalized=NormalizedQualifierValue(
                value=qualifier.value,
                unit=qualifier.unit,
            ),
            source_type="clinician_review",
            normalization_status="success",
        )
        for index, qualifier in enumerate(replacement.qualifiers)
    ]


def _reviewed_event_id(
    review_key: str,
    action: str,
    replacement: StructuredEventReplacement,
) -> str:
    payload = f"{review_key}|{action}|{replacement.model_dump_json()}"
    return "evt_reviewed_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _event_sort_key(event: ClinicalEvent) -> tuple[int, str]:
    return event.evidence[0].turn_index, event.event_id


async def request_actionable_review_node(state: ClinicalNoteState) -> dict:
    if not state.get("has_blocking_review_items"):
        return {"workflow_status": "processing"}
    current_round = state.get("actionable_review_round", 0)
    max_rounds = state.get("max_actionable_review_rounds", 2)
    if current_round >= max_rounds:
        return {
            "workflow_status": "actionable_review_exhausted",
            "errors": [
                *state.get("errors", []),
                f"Đã đạt giới hạn {max_rounds} vòng actionable review nhưng vẫn còn item blocking.",
            ],
        }
    request = build_actionable_review_request(state)
    from langgraph.types import interrupt

    response = interrupt(request.model_dump(mode="json"))
    return apply_actionable_review_response(state, request, response)


__all__ = [
    "apply_actionable_review_response",
    "build_actionable_review_request",
    "request_actionable_review_node",
]
