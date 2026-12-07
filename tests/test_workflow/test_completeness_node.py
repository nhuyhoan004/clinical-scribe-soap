from pathlib import Path

import pytest

from src.completeness import load_completeness_template
from src.extraction.event_models import (
    CandidateEventsLLMOutput,
    ClinicalEvent,
    ClinicalEventsOutput,
    EventEvidence,
    EventExtractionIssue,
)
from src.extraction.grounding import resolve_and_ground_clinical_events
from src.extraction.models import SourceSpan
from src.transcript import normalize_transcript
from src.workflow.nodes.completeness import (
    detect_missing_fields_node,
    generate_clarification_questions_node,
)
from src.workflow.nodes.routing import route_clinical_events_node

TEMPLATE_PATH = Path(__file__).parents[2] / "config" / "completeness" / "general_outpatient.json"


def event(event_id, event_type, text, context, temporal="active", verification="not_applicable"):
    span = SourceSpan(start=0, end=len(text))
    return ClinicalEvent(
        event_id=event_id,
        event_type=event_type,
        documentation_context=context,
        concept=text,
        display_text=text,
        polarity="affirmed",
        temporal_status=temporal,
        verification_status=verification,
        evidence=[
            EventEvidence(
                source_id="src_test",
                turn_index=0,
                mention_quote=text,
                context_quote=text,
                mention_span=span,
                context_span=span,
            )
        ],
        validation_status="accepted",
    )


def template():
    return load_completeness_template(TEMPLATE_PATH)


def full_events():
    return ClinicalEventsOutput(
        events=[
            event("evt_s", "symptom", "ho", "patient_report"),
            event("evt_a", "condition", "viêm họng", "clinician_assessment", verification="working"),
            event("evt_p", "care_action", "tái khám", "clinician_plan", temporal="planned"),
        ]
    )


async def routed_state(state: dict) -> dict:
    return {**state, **await route_clinical_events_node(state)}


@pytest.mark.asyncio
async def test_missing_assessment_and_plan_are_warnings_for_partial_note():
    state = {
        "clinical_events": ClinicalEventsOutput(events=[event("evt_s", "symptom", "ho", "patient_report")]),
        "extraction_status": "success",
    }
    state = await routed_state(state)

    detected = await detect_missing_fields_node(state, template=template())
    questions = await generate_clarification_questions_node({**state, **detected})

    assert detected["workflow_status"] == "ready_for_soap"
    assert detected["ready_for_generation"] is True
    assert detected["has_blocking_missing_fields"] is False
    missing = {field.field: field.severity for field in detected["missing_fields"]}
    assert missing["assessment"] == "warning"
    assert missing["plan"] == "warning"
    assert questions["clarification_questions"] == []
    assert questions["workflow_status"] == "ready_for_soap"


@pytest.mark.asyncio
async def test_ready_path_uses_facts_from_canonical_routing_boundary():
    state = {
        "clinical_events": full_events(),
        "extraction_status": "success",
    }
    state = await routed_state(state)

    result = await detect_missing_fields_node(state, template=template())

    assert result["workflow_status"] == "ready_for_soap"
    assert result["ready_for_generation"] is True
    assert result["has_blocking_missing_fields"] is False
    assert result["has_blocking_review_items"] is False
    assert [field.field for field in result["missing_fields"]] == ["allergy", "medication"]


@pytest.mark.asyncio
async def test_undifferentiated_assessment_is_renderable_with_confirmation_warning():
    state = {
        "clinical_events": ClinicalEventsOutput(
            events=[
                event("evt_s", "symptom", "ho", "patient_report"),
                event(
                    "evt_a",
                    "condition",
                    "chưa xác định chẩn đoán",
                    "clinician_assessment",
                    verification="undifferentiated",
                ),
                event(
                    "evt_p",
                    "care_action",
                    "tái khám",
                    "clinician_plan",
                    temporal="planned",
                ),
            ]
        ),
        "extraction_status": "success",
    }
    state = await routed_state(state)

    detected = await detect_missing_fields_node(state, template=template())
    questions = await generate_clarification_questions_node({**state, **detected})

    diagnostic = next(item for item in detected["missing_field_diagnostics"] if item.field == "assessment")
    assert diagnostic.reason == "insufficient_semantics"
    assessment = next(item for item in detected["missing_fields"] if item.field == "assessment")
    assert assessment.severity == "warning"
    assert "cần bác sĩ xác nhận" in assessment.reason
    assert detected["has_blocking_missing_fields"] is False
    assert detected["workflow_status"] == "ready_for_soap"
    assert questions["clarification_questions"] == []
    projected = next(fact for fact in detected["clinical_facts"].facts if fact.fact_id == "evt_a")
    assert projected.category == "assessment"
    assert projected.assessment_type == "undifferentiated"


@pytest.mark.asyncio
async def test_node_exposes_review_blocker_separately_from_missing_field():
    suspect = event(
        "evt_a",
        "condition",
        "viêm phổi",
        "patient_report",
        verification="not_applicable",
    ).model_copy(update={"polarity": "uncertain", "validation_status": "needs_review"})
    issue = EventExtractionIssue(
        event_id="evt_a",
        turn_index=1,
        issue_type="provenance_conflict",
        severity="critical",
        message="Patient condition is not a clinician assessment.",
    )
    state = {
        "clinical_events": ClinicalEventsOutput(
            events=[
                event("evt_s", "symptom", "ho", "patient_report"),
                suspect,
                event("evt_p", "care_action", "tái khám", "clinician_plan", temporal="planned"),
            ],
            issues=[issue],
            status="degraded",
        ),
        "extraction_status": "degraded",
    }
    state = await routed_state(state)

    result = await detect_missing_fields_node(state, template=template())

    assert "assessment" in {item.field for item in result["missing_fields"]}
    assert result["has_blocking_review_items"] is True
    assert result["actionable_review_items"][0].reason == "provenance_conflict"
    assert result["ready_for_generation"] is False
    assert result["workflow_status"] == "needs_clarification"


@pytest.mark.asyncio
async def test_failed_extraction_is_a_safe_stop_for_completeness():
    state = {
        "clinical_events": ClinicalEventsOutput(status="failed"),
        "extraction_status": "failed",
    }

    result = await detect_missing_fields_node(state, template=template())

    assert result == {"workflow_status": "extraction_failed"}


@pytest.mark.asyncio
async def test_patient_condition_reclassification_is_non_blocking_and_subjective_only():
    raw = "BN: Tôi ho và nghĩ mình bị viêm phổi."
    normalization = normalize_transcript(raw)
    events = resolve_and_ground_clinical_events(
        CandidateEventsLLMOutput.model_validate(
            {
                "turns": [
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
                            },
                            {
                                "evidence_quote": "nghĩ mình bị viêm phổi",
                                "event_type": "condition",
                                "polarity": "uncertain",
                                "temporal_status": "active",
                                "verification_status": "working",
                                "qualifiers": [],
                            },
                        ],
                        "unresolved_quotes": [],
                    }
                ]
            }
        ),
        raw,
        normalization,
    )

    state = await routed_state({"clinical_events": events, "extraction_status": events.status})
    result = await detect_missing_fields_node(state, template=template())

    categories = {fact.category for fact in result["clinical_facts"].facts}
    assert categories == {"symptom", "other"}
    assert "assessment" not in categories
    assert result["has_blocking_review_items"] is False
    assert result["ready_for_generation"] is True
    assert result["workflow_status"] == "ready_for_soap"
