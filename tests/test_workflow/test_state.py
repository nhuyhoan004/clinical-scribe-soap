import json

from src.workflow.state import (
    ClinicalWorkflowResult,
    initialize_workflow_state,
    serialize_state,
)


def test_state_has_required_fields_with_descriptions():
    expected = {
        "transcript",
        "normalized_text",
        "normalization",
        "clinical_facts",
        "extraction_status",
        "soap_output",
        "icd_eligibility",
        "icd_suggestions",
        "icd_retrieval_status",
        "icd_retrieval_metadata",
        "review_package",
        "missing_fields",
        "actionable_review_items",
        "actionable_review_history",
        "resolved_actionable_review_keys",
        "ready_for_generation",
        "workflow_status",
        "errors",
    }

    assert expected <= set(ClinicalWorkflowResult.model_fields)
    for name in expected:
        assert ClinicalWorkflowResult.model_fields[name].description


def test_state_serializes_to_json_for_debugging():
    state = ClinicalWorkflowResult(transcript="Bệnh nhân ho 3 ngày")

    payload = serialize_state(state)

    assert json.loads(payload)["transcript"] == "Bệnh nhân ho 3 ngày"


def test_initial_state_contains_every_canonical_result_field():
    state = initialize_workflow_state("BN: ho.", "run-1")

    assert set(state) == set(ClinicalWorkflowResult.model_fields)
    assert state["workflow_run_id"] == "run-1"
    assert state["clinical_facts"] is None
    assert state["completeness_output"] is None
    assert state["actionable_review_items"] == []
    assert state["actionable_review_history"] == []
    assert state["resolved_actionable_review_keys"] == []
    assert state["actionable_review_round"] == 0
    assert state["ready_for_generation"] is False
    assert state["clarification_questions"] == []
    assert state["soap_output"] is None
    assert state["review_package"] is None
