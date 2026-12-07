import json

import pytest

from src.completeness.checker import (
    format_clarification_questions,
)
from src.completeness.models import (
    ClarificationAnswer,
    EventCompletenessOutput,
    MissingField,
    MissingFieldDiagnostic,
)
from src.extraction.event_models import EventExtractionIssue
from src.transcript.language import TranscriptLanguageValidation
from src.workflow.nodes.clarification import (
    apply_clarification_response,
    build_clarification_request,
    request_clarification_node,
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


class ClarificationGateway:
    def __init__(self):
        self.calls = 0

    async def structured(self, prompt: str, output_schema):
        self.calls += 1
        turns = [
            {
                "turn_index": 0,
                "events": [
                    {
                        "evidence_quote": "ho",
                        "event_type": "symptom",
                        "polarity": "affirmed",
                        "temporal_status": "active",
                        "verification_status": None,
                        "qualifiers": [],
                    }
                ],
                "unresolved_quotes": [],
            }
        ]
        if self.calls > 1:
            turns.append(
                {
                    "turn_index": 1,
                    "events": [
                        {
                            "evidence_quote": "Theo dõi và tái khám sau ba ngày",
                            "event_type": "care_action",
                            "polarity": "affirmed",
                            "temporal_status": "planned",
                            "verification_status": None,
                            "qualifiers": [],
                        }
                    ],
                    "unresolved_quotes": [],
                }
            )
        return output_schema.model_validate({"turns": turns})


class ProgressiveClarificationGateway(ClarificationGateway):
    async def structured(self, prompt: str, output_schema):
        self.calls += 1
        turns = [
            {
                "turn_index": 0,
                "events": [
                    {
                        "evidence_quote": "ho",
                        "event_type": "symptom",
                        "polarity": "affirmed",
                        "temporal_status": "active",
                        "verification_status": None,
                        "qualifiers": [],
                    }
                ],
                "unresolved_quotes": [],
            }
        ]
        if self.calls >= 2:
            turns.append(
                {
                    "turn_index": 1,
                    "events": [
                        {
                            "evidence_quote": "Theo dõi và tái khám sau ba ngày",
                            "event_type": "care_action",
                            "polarity": "affirmed",
                            "temporal_status": "planned",
                            "verification_status": None,
                            "qualifiers": [],
                        }
                    ],
                    "unresolved_quotes": [],
                }
            )
        return output_schema.model_validate({"turns": turns})


class UndifferentiatedCompleteGateway:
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
            if "chưa xác định chẩn đoán" in text:
                events.append(
                    {
                        "concept_quote": "chẩn đoán",
                        "evidence_quote": "chưa xác định chẩn đoán",
                        "event_type": "condition",
                        "polarity": "uncertain",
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
async def test_missing_assessment_and_plan_create_partial_note_without_clarification(
    isolated_hitl_runtime,
):
    gateway = ClarificationGateway()
    graph = isolated_hitl_runtime.build_graph(
        llm_gateway=gateway,
        language_validator=allow_language,
    )
    config = {"configurable": {"thread_id": "hitl-test"}}

    result = await graph.ainvoke(
        initialize_workflow_state("BN: ho.\n", "hitl-test"),
        config=config,
    )

    assert result["workflow_status"] == "pending_review"
    assert result["soap_output"].subjective
    assert result["soap_output"].assessment == []
    assert result["soap_output"].plan == []
    missing = {item.field: item.severity for item in result["missing_fields"]}
    assert missing["assessment"] == "warning"
    assert missing["plan"] == "warning"
    assert result["clarification_history"] == []
    assert gateway.calls == 1
    isolated_hitl_runtime.assert_no_icd_calls()


@pytest.mark.asyncio
async def test_partial_note_checkpoint_has_no_unsafe_serializer_events(
    isolated_hitl_runtime,
    serde_events,
):
    gateway = ProgressiveClarificationGateway()
    graph = isolated_hitl_runtime.build_graph(
        llm_gateway=gateway,
        language_validator=allow_language,
    )
    config = {"configurable": {"thread_id": "hitl-two-rounds"}}

    result = await graph.ainvoke(
        initialize_workflow_state("BN: ho.\n", "hitl-two-rounds"),
        config=config,
    )

    assert result["workflow_status"] == "pending_review"
    assert result["clarification_history"] == []
    assert gateway.calls == 1
    isolated_hitl_runtime.assert_no_icd_calls()
    assert serde_events == []


@pytest.mark.asyncio
async def test_undifferentiated_assessment_generates_soap_and_provisional_icd_lookup(
    isolated_hitl_runtime,
):
    gateway = UndifferentiatedCompleteGateway()
    graph = isolated_hitl_runtime.build_graph(
        llm_gateway=gateway,
        language_validator=allow_language,
    )
    config = {"configurable": {"thread_id": "confirm-undetermined"}}
    transcript = "BN: ho.\nBS: chưa xác định chẩn đoán, tái khám sau ba ngày.\n"

    final = await graph.ainvoke(
        initialize_workflow_state(transcript, "confirm-undetermined"),
        config=config,
    )

    assessment = next(
        event for event in final["clinical_events"].events if event.documentation_context == "clinician_assessment"
    )
    assert final["workflow_status"] == "pending_review"
    assert final["transcript"] == transcript
    assert final["icd_retrieval_status"] == "abstained"
    assert final["soap_output"].assessment[0].text == "chưa xác định chẩn đoán"
    assert assessment.verification_status == "undifferentiated"
    assert assessment.clinician_attestation is None
    assert assessment.evidence[0].evidence_type == "transcript_span"
    assert final["icd_eligibility"].status == "eligible"
    warning_codes = {warning.code for warning in final["review_package"].review_warnings}
    assert "undifferentiated_assessment_provisional" in warning_codes
    assert gateway.calls == 1
    isolated_hitl_runtime.assert_isolated_retrieval(final)


def test_missing_diagnostic_links_rejected_candidate_to_question():
    issue = EventExtractionIssue(
        event_id="evt_002",
        turn_index=0,
        raw_quote="Tôi nghĩ mình bị viêm phổi",
        issue_type="semantic_contract_error",
        severity="critical",
        message="Assessment phải đến từ bác sĩ.",
    )
    completeness = EventCompletenessOutput(
        missing_fields=[
            MissingField(
                field="assessment",
                severity="blocking",
                required_source="doctor",
                reason="missing",
                question_hint="Bác sĩ đánh giá hiện tại là gì?",
            )
        ],
        has_blocking_missing_fields=True,
        actionable_review_items=[],
        has_blocking_review_items=False,
        ready_for_generation=False,
        missing_field_diagnostics=[
            MissingFieldDiagnostic(
                field="assessment",
                reason="insufficient_semantics",
                related_issues=[issue],
            )
        ],
    )

    questions = format_clarification_questions(completeness)

    assert questions[0].missing_reason == "insufficient_semantics"
    assert questions[0].related_issues == [issue]


def test_clarification_rejects_patient_answer_for_doctor_field():
    state = initialize_workflow_state("BN: ho.\n", "hitl-source")
    state.update(
        extraction_status="success",
        has_blocking_missing_fields=True,
        clarification_questions=[
            {
                "field": "assessment",
                "question": "Bác sĩ đánh giá hiện tại là gì?",
                "required_source": "doctor",
            }
        ],
    )
    request = build_clarification_request(state)

    with pytest.raises(ValueError, match="phải được bác sĩ cung cấp"):
        apply_clarification_response(
            state,
            request,
            {
                "answers": [
                    {
                        "field": "assessment",
                        "speaker": "patient",
                        "text": "Tôi bị viêm phổi.",
                    }
                ]
            },
        )


def test_clarification_answer_rejects_embedded_speaker_prefix():
    with pytest.raises(ValueError, match="speaker prefix"):
        ClarificationAnswer(
            field="plan",
            speaker="doctor",
            text="BN: Tôi tự chẩn đoán viêm phổi.",
        )


@pytest.mark.asyncio
async def test_clarification_stops_after_round_limit():
    state = initialize_workflow_state("BN: ho.\n", "hitl-limit")
    state.update(
        extraction_status="success",
        has_blocking_missing_fields=True,
        clarification_round=2,
        max_clarification_rounds=2,
        workflow_status="needs_clarification",
    )

    result = await request_clarification_node(state)

    assert result["workflow_status"] == "clarification_exhausted"
    assert "2 vòng" in result["errors"][0]
