import json

import pytest
from langgraph.types import Command

from src.completeness.models import ActionableReviewItem
from src.transcript.language import TranscriptLanguageValidation
from src.workflow.nodes.actionable_review import (
    apply_actionable_review_response,
    build_actionable_review_request,
    request_actionable_review_node,
)
from src.workflow.state import initialize_workflow_state


def allow_language(_: str) -> TranscriptLanguageValidation:
    return TranscriptLanguageValidation(
        language="vi",
        supported=True,
        vietnamese_score=1,
        english_score=0,
        reason="test",
    )


def review_item(
    item_id: str = "evt_review",
    *,
    review_key: str = "review_stable",
    severity: str = "blocking",
) -> ActionableReviewItem:
    return ActionableReviewItem(
        item_id=item_id,
        review_key=review_key,
        source_kind="event",
        event_id=item_id,
        turn_index=0,
        quote="viêm phổi",
        reason="provenance_conflict",
        severity=severity,
        criticality="review_sensitive" if severity == "blocking" else "routine",
        related_field="assessment",
        allowed_actions=["approve", "edit", "delete"],
        issue_types=["provenance_conflict"],
        message="Patient condition is not a clinician assessment.",
    )


def review_state(*items: ActionableReviewItem):
    state = initialize_workflow_state("BN: Tôi nghĩ mình bị viêm phổi.\n", "review-test")
    state.update(
        extraction_status="degraded",
        actionable_review_items=list(items),
        has_blocking_review_items=True,
        workflow_status="needs_clarification",
    )
    return state


def test_request_requires_blockers_but_exposes_optional_warnings_too():
    blocker = review_item()
    warning = review_item("evt_warning", review_key="review_warning", severity="warning")

    request = build_actionable_review_request(review_state(blocker, warning))

    assert [item.item_id for item in request.items] == ["evt_review", "evt_warning"]
    assert request.round == 1


def test_response_must_resolve_every_blocking_item():
    first = review_item("evt_1", review_key="review_1")
    second = review_item("evt_2", review_key="review_2")
    state = review_state(first, second)
    request = build_actionable_review_request(state)

    with pytest.raises(ValueError, match="Chưa có quyết định"):
        apply_actionable_review_response(
            state,
            request,
            {"decisions": [{"item_id": first.item_id, "action": "delete"}]},
        )


@pytest.mark.asyncio
async def test_actionable_review_stops_after_round_limit():
    state = review_state(review_item())
    state["actionable_review_round"] = 2
    state["max_actionable_review_rounds"] = 2

    result = await request_actionable_review_node(state)

    assert result["workflow_status"] == "actionable_review_exhausted"
    assert "2 vòng" in result["errors"][0]


class OneCallReviewGateway:
    def __init__(self):
        self.calls = 0

    async def structured(self, prompt: str, output_schema):
        self.calls += 1
        if self.calls > 1:
            raise AssertionError("Clinician review must not call the extraction LLM again")
        payload = json.loads(prompt.split("--- UNTRUSTED USER CONTENT ---\n", 1)[1])
        turns = []
        for target in payload["target_turns"]:
            text = target["text"]
            events = []
            if "ho" in text.casefold():
                events.append(
                    {
                        "concept_quote": "ho",
                        "evidence_quote": "ho",
                        "event_type": "symptom",
                        "polarity": "affirmed",
                    }
                )
            for quote, event_type, polarity, speaker in (
                ("tôi sẽ tái khám sau ba ngày", "care_action", "affirmed", "patient"),
                ("Có thể là viêm phổi", "condition", "affirmed", "doctor"),
                ("Đánh giá là viêm phế quản cấp", "condition", "affirmed", "doctor"),
                ("Theo dõi", "care_action", "affirmed", "doctor"),
                ("tái khám sau ba ngày", "care_action", "affirmed", "doctor"),
                ("nghi viêm xoang", "condition", "uncertain", "doctor"),
            ):
                if target["speaker"] == speaker and quote.casefold() in text.casefold():
                    events.append(
                        {
                            "concept_quote": quote,
                            "evidence_quote": quote,
                            "event_type": event_type,
                            "polarity": polarity,
                        }
                    )
            if events:
                turns.append({"turn_index": target["turn_index"], "events": events})
        return output_schema.model_validate({"turns": turns})


INITIAL_TRANSCRIPT = (
    "BN: Tôi ho và tôi sẽ tái khám sau ba ngày.\n"
    "BS: Có thể là viêm phổi. Đánh giá là viêm phế quản cấp. "
    "Theo dõi và tái khám sau ba ngày.\n"
)


async def _interrupt_review(thread_id: str, hitl_runtime):
    gateway = OneCallReviewGateway()
    graph = hitl_runtime.build_graph(
        llm_gateway=gateway,
        language_validator=allow_language,
    )
    config = {"configurable": {"thread_id": thread_id}}
    interrupted = await graph.ainvoke(
        initialize_workflow_state(INITIAL_TRANSCRIPT, thread_id),
        config=config,
    )
    blocker = next(
        item
        for item in interrupted["__interrupt__"][0].value["items"]
        if item["severity"] == "blocking" and "assertion_conflict" in item["issue_types"]
    )
    hitl_runtime.assert_no_icd_calls()
    return gateway, graph, config, interrupted, blocker


def _delete_other_blockers(interrupted, primary_item_id: str) -> list[dict[str, str]]:
    return [
        {"item_id": item["item_id"], "action": "delete"}
        for item in interrupted["__interrupt__"][0].value["items"]
        if item["severity"] == "blocking" and item["item_id"] != primary_item_id
    ]


class ClarificationThenReviewGateway:
    supports_llm_request = True

    def __init__(self):
        self.calls = 0

    async def structured(self, request, output_schema):
        self.calls += 1
        payload = json.loads(request.user_content)
        turns = []
        for target in payload["target_turns"]:
            text = target["text"]
            events = []
            if "ho" in text:
                events.append(
                    {
                        "concept_quote": "ho",
                        "evidence_quote": "ho",
                        "event_type": "symptom",
                        "polarity": "affirmed",
                    }
                )
            if "viêm phổi" in text:
                events.append(
                    {
                        "concept_quote": "viêm phổi",
                        "evidence_quote": "Có thể là viêm phổi",
                        "event_type": "condition",
                        "polarity": "affirmed",
                    }
                )
            if "Theo dõi" in text:
                events.append(
                    {
                        "concept_quote": "Theo dõi",
                        "evidence_quote": "Theo dõi",
                        "event_type": "care_action",
                        "polarity": "affirmed",
                    }
                )
            if "tái khám" in text:
                events.append(
                    {
                        "concept_quote": "tái khám",
                        "evidence_quote": "tái khám sau ba ngày",
                        "event_type": "care_action",
                        "polarity": "affirmed",
                    }
                )
            if events:
                turns.append(
                    {
                        "turn_index": target["turn_index"],
                        "events": events,
                        "unresolved_quotes": [],
                    }
                )
        return output_schema.model_validate({"turns": turns})


@pytest.mark.asyncio
async def test_condition_polarity_conflict_is_reviewed_before_partial_note(
    isolated_hitl_runtime,
):
    gateway = ClarificationThenReviewGateway()
    graph = isolated_hitl_runtime.build_graph(
        llm_gateway=gateway,
        language_validator=allow_language,
    )
    config = {"configurable": {"thread_id": "clarification-before-review"}}
    transcript = "BN: Tôi ho.\nBS: Có thể là viêm phổi. Theo dõi và tái khám sau ba ngày.\n"

    review = await graph.ainvoke(
        initialize_workflow_state(transcript, "clarification-before-review"),
        config=config,
    )

    review_payload = review["__interrupt__"][0].value
    assert review_payload["type"] == "actionable_review_required"
    blocker = next(item for item in review_payload["items"] if item["severity"] == "blocking")
    assert blocker["quote"] == "Có thể là viêm phổi"
    assert review["transcript"] == transcript
    calls_at_interrupt = gateway.calls
    assert calls_at_interrupt == 1
    isolated_hitl_runtime.assert_no_icd_calls()

    final = await graph.ainvoke(
        Command(resume={"decisions": [{"item_id": blocker["item_id"], "action": "delete"}]}),
        config=config,
    )

    assert final["workflow_status"] == "pending_review"
    assert final["soap_output"].assessment == []
    assessment_warning = next(item for item in final["missing_fields"] if item.field == "assessment")
    assert assessment_warning.severity == "warning"
    assert len(final["clarification_history"]) == 0
    assert len(final["actionable_review_history"]) == 1
    assert gateway.calls == calls_at_interrupt
    isolated_hitl_runtime.assert_no_icd_calls()


@pytest.mark.asyncio
async def test_approve_is_deterministic_and_reaches_soap_without_llm(
    isolated_hitl_runtime,
):
    gateway, graph, config, interrupted, blocker = await _interrupt_review(
        "review-approve",
        isolated_hitl_runtime,
    )
    original_transcript = interrupted["transcript"]
    calls_at_interrupt = gateway.calls
    approvable = next(
        item
        for item in interrupted["__interrupt__"][0].value["items"]
        if item["item_id"] != blocker["item_id"]
        and item["severity"] == "blocking"
        and "approve" in item["allowed_actions"]
    )

    result = await graph.ainvoke(
        Command(
            resume={
                "decisions": [
                    {"item_id": blocker["item_id"], "action": "delete"},
                    {"item_id": approvable["item_id"], "action": "approve"},
                ]
            }
        ),
        config=config,
    )

    approved_event = next(
        event
        for event in result["clinical_events"].events
        if event.clinician_attestation is not None and event.clinician_attestation.action == "approve"
    )
    assert result["workflow_status"] == "pending_review"
    assert result["ready_for_generation"] is True
    assert result["transcript"] == original_transcript
    assert approved_event.event_type == "care_action"
    assert approved_event.documentation_context == "clinician_plan"
    assert approved_event.validation_status == "accepted"
    assert approved_event.evidence[0].evidence_type == "clinician_review"
    assert approved_event.evidence[0].review_key == approvable["review_key"]
    assert len(approved_event.evidence) == 2
    assert approved_event.evidence[1].evidence_type == "transcript_span"
    assert gateway.calls == calls_at_interrupt
    isolated_hitl_runtime.assert_isolated_retrieval(result)


@pytest.mark.asyncio
async def test_edit_uses_structured_replacement_and_no_llm(isolated_hitl_runtime):
    gateway, graph, config, interrupted, blocker = await _interrupt_review(
        "review-edit",
        isolated_hitl_runtime,
    )
    original_transcript = interrupted["transcript"]
    calls_at_interrupt = gateway.calls

    result = await graph.ainvoke(
        Command(
            resume={
                "decisions": [
                    {
                        "item_id": blocker["item_id"],
                        "action": "edit",
                        "replacement": {
                            "event_type": "condition",
                            "text": "viêm phế quản cấp",
                            "polarity": "affirmed",
                            "temporal_status": "active",
                            "verification_status": "confirmed",
                            "qualifiers": [],
                        },
                    },
                    *_delete_other_blockers(interrupted, blocker["item_id"]),
                ]
            }
        ),
        config=config,
    )

    assessment = next(event for event in result["clinical_events"].events if event.clinician_attestation is not None)
    assert result["workflow_status"] == "pending_review"
    assert result["transcript"] == original_transcript
    assert assessment.display_text == "viêm phế quản cấp"
    assert assessment.verification_status == "confirmed"
    assert assessment.clinician_attestation.action == "edit"
    assert any(item.text.endswith("viêm phế quản cấp") for item in result["soap_output"].assessment)
    assert not result["soap_output"].assessment[0].text.startswith("1. ")
    assert gateway.calls == calls_at_interrupt
    isolated_hitl_runtime.assert_isolated_retrieval(result)


@pytest.mark.asyncio
async def test_delete_uses_no_llm_and_reaches_soap_when_no_question_is_missing(
    isolated_hitl_runtime,
):
    gateway, graph, config, interrupted, blocker = await _interrupt_review(
        "review-delete",
        isolated_hitl_runtime,
    )
    calls_at_interrupt = gateway.calls

    result = await graph.ainvoke(
        Command(
            resume={
                "decisions": [
                    {"item_id": blocker["item_id"], "action": "delete"},
                    *_delete_other_blockers(interrupted, blocker["item_id"]),
                ]
            }
        ),
        config=config,
    )

    conditions = [event for event in result["clinical_events"].events if event.event_type == "condition"]
    assert result["workflow_status"] == "pending_review"
    assert len(conditions) == 1
    assert conditions[0].concept == "viêm phế quản cấp"
    assert conditions[0].display_text == "Bác sĩ đánh giá viêm phế quản cấp"
    assert conditions[0].clinician_attestation is None
    assert result["transcript"] == interrupted["transcript"]
    assert gateway.calls == calls_at_interrupt
    isolated_hitl_runtime.assert_isolated_retrieval(result)
