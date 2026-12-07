from __future__ import annotations

import hashlib

from pydantic import ValidationError

from src.completeness.models import (
    ClarificationAnswer,
    ClarificationHistoryEntry,
    ClarificationQuestion,
    ClarificationRequest,
    ClarificationResponse,
)
from src.extraction.event_models import (
    ClinicalEvent,
    ClinicalEventsOutput,
    ClinicianReviewAttestation,
    EventEvidence,
)
from src.workflow.state import ClinicalNoteState


def _questions_from_state(state: ClinicalNoteState) -> list[ClarificationQuestion]:
    return [
        item if isinstance(item, ClarificationQuestion) else ClarificationQuestion.model_validate(item)
        for item in state.get("clarification_questions", [])
    ]


def _history_from_state(
    values: object,
) -> list[ClarificationHistoryEntry]:
    if not isinstance(values, list):
        return []
    return [
        item if isinstance(item, ClarificationHistoryEntry) else ClarificationHistoryEntry.model_validate(item)
        for item in values
    ]


def build_clarification_request(state: ClinicalNoteState) -> ClarificationRequest:
    questions = _questions_from_state(state)
    if not questions:
        raise ValueError("Không thể yêu cầu làm rõ khi không có trường blocking bị thiếu.")
    extraction_status = state.get("extraction_status")
    if extraction_status not in {"success", "degraded"}:
        raise ValueError("Chỉ có thể yêu cầu làm rõ sau một lần trích xuất còn sử dụng được.")
    return ClarificationRequest(
        workflow_run_id=state.get("workflow_run_id"),
        round=state.get("clarification_round", 0) + 1,
        max_rounds=state.get("max_clarification_rounds", 2),
        extraction_status=extraction_status,
        questions=questions,
    )


def apply_clarification_response(
    state: ClinicalNoteState,
    request: ClarificationRequest,
    raw_response: object,
) -> dict:
    try:
        response = (
            raw_response
            if isinstance(raw_response, ClarificationResponse)
            else ClarificationResponse.model_validate(raw_response)
        )
    except ValidationError as exc:
        raise ValueError(f"Phản hồi làm rõ không đúng schema: {exc}") from exc

    question_by_field = {question.field: question for question in request.questions}
    for answer in response.answers:
        question = question_by_field.get(answer.field)
        if question is None:
            raise ValueError(f"Phản hồi chứa trường không được yêu cầu: {answer.field}")
        if answer.action not in question.allowed_actions:
            raise ValueError(f"action='{answer.action}' không được phép cho trường '{answer.field}'")
        if question.required_source == "doctor" and answer.speaker != "doctor":
            raise ValueError(
                f"Trường '{answer.field}' phải được bác sĩ cung cấp; speaker='{answer.speaker}' không hợp lệ."
            )

    appended_turns = [
        f"{'BS' if answer.speaker == 'doctor' else 'BN'}: {answer.text}"
        for answer in response.answers
        if answer.action == "provide_information"
    ]
    history = _history_from_state(state.get("clarification_history", []))
    history.append(ClarificationHistoryEntry(request=request, response=response))
    patch = {
        "clarification_round": request.round,
        "clarification_history": history,
        "workflow_status": "processing" if appended_turns else "facts_extracted",
    }
    if appended_turns:
        transcript = state.get("transcript", "").rstrip()
        patch["transcript"] = "\n".join([transcript, *appended_turns]).strip() + "\n"
    return patch


def materialize_native_clarification_events(
    events_output: ClinicalEventsOutput,
    history_values: object,
) -> ClinicalEventsOutput:
    """Project the latest structured diagnosis response without an extraction LLM call."""

    selected: tuple[ClarificationHistoryEntry, ClarificationAnswer] | None = None
    for entry in _history_from_state(history_values):
        for answer in entry.response.answers:
            if answer.field == "assessment" and answer.action in {
                "provide_diagnosis",
                "confirm_undetermined",
            }:
                selected = entry, answer
    if selected is None:
        return events_output

    entry, answer = selected
    review_key = _clarification_review_key(entry, answer)
    event = _clarification_assessment_event(entry, answer, review_key)
    superseded_ids = {item.event_id for item in events_output.events if _is_superseded_assessment(item)}
    retained_events = [
        item for item in events_output.events if item.event_id not in superseded_ids and item.event_id != event.event_id
    ]
    issues = [issue for issue in events_output.issues if issue.event_id not in superseded_ids]
    events = [*retained_events, event]
    status = (
        "degraded"
        if issues
        or events_output.review_candidates
        or events_output.unresolved_spans
        or any(item.validation_status == "needs_review" for item in events)
        else "success"
    )
    return ClinicalEventsOutput(
        events=events,
        review_candidates=events_output.review_candidates,
        unresolved_spans=events_output.unresolved_spans,
        status=status,
        issues=issues,
    )


def _is_superseded_assessment(event: ClinicalEvent) -> bool:
    if event.event_type != "condition" or event.documentation_context != "clinician_assessment":
        return False
    attestation = event.clinician_attestation
    return event.verification_status == "undifferentiated" or bool(
        attestation is not None and attestation.original_source_kind == "clarification"
    )


def _clarification_review_key(
    entry: ClarificationHistoryEntry,
    answer: ClarificationAnswer,
) -> str:
    payload = "|".join(
        [
            entry.request.workflow_run_id or "",
            str(entry.request.round),
            answer.field,
            answer.action,
            answer.text or "",
        ]
    )
    return "clarification_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _clarification_assessment_event(
    entry: ClarificationHistoryEntry,
    answer: ClarificationAnswer,
    review_key: str,
) -> ClinicalEvent:
    is_undetermined = answer.action == "confirm_undetermined"
    text = "Chưa xác định chẩn đoán tại thời điểm hiện tại." if is_undetermined else answer.text
    if text is None:  # Defensive guard; ClarificationAnswer validates this contract.
        raise ValueError("Diagnosis clarification requires text.")
    event_payload = f"{review_key}|{answer.action}|{text}"
    event_id = "evt_clarified_" + hashlib.sha256(event_payload.encode("utf-8")).hexdigest()[:16]
    item_id = f"clarification:assessment:{entry.request.round}"
    return ClinicalEvent(
        event_id=event_id,
        event_type="condition",
        documentation_context="clinician_assessment",
        source_speaker="doctor",
        concept=text,
        display_text=text,
        polarity="uncertain" if is_undetermined else "affirmed",
        temporal_status="active",
        verification_status="undifferentiated" if is_undetermined else "working",
        evidence=[
            EventEvidence(
                evidence_type="clinician_review",
                source_id=f"clinician_clarification:{review_key}",
                turn_index=max(0, entry.request.round - 1),
                mention_quote=text,
                context_quote=text,
                review_key=review_key,
            )
        ],
        validation_status="accepted",
        claim_resolution="clinician_review",
        clinician_attestation=ClinicianReviewAttestation(
            review_key=review_key,
            item_id=item_id,
            action=answer.action,
            original_source_kind="clarification",
        ),
    )


async def request_clarification_node(state: ClinicalNoteState) -> dict:
    """Pause only for blocking missing fields, then append validated human answers."""

    if not state.get("has_blocking_missing_fields"):
        return {"workflow_status": "ready_for_soap"}

    current_round = state.get("clarification_round", 0)
    max_rounds = state.get("max_clarification_rounds", 2)
    if current_round >= max_rounds:
        return {
            "workflow_status": "clarification_exhausted",
            "errors": [
                *state.get("errors", []),
                f"Đã đạt giới hạn {max_rounds} vòng làm rõ nhưng vẫn thiếu trường bắt buộc.",
            ],
        }

    request = build_clarification_request(state)
    from langgraph.types import interrupt

    response = interrupt(request.model_dump(mode="json"))
    return apply_clarification_response(state, request, response)


__all__ = [
    "apply_clarification_response",
    "build_clarification_request",
    "materialize_native_clarification_events",
    "request_clarification_node",
]
