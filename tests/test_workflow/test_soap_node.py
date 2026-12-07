import pytest

from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.workflow.nodes.soap import compose_soap_node


def _fact(fact_id: str, category: str) -> ClinicalFact:
    return ClinicalFact(
        fact_id=fact_id,
        category=category,
        concept=fact_id,
        text=fact_id,
        assertion="present",
        temporality="planned" if category == "plan" else "current",
        evidence=[
            FactEvidence(
                turn_index=0,
                quote=fact_id,
                source_span=SourceSpan(start=0, end=len(fact_id)),
            )
        ],
        assessment_type="undifferentiated" if category == "assessment" else None,
    )


def _facts() -> ClinicalFactsOutput:
    return ClinicalFactsOutput(
        facts=[
            _fact("S1", "symptom"),
            _fact("A1", "assessment"),
            _fact("P1", "plan"),
        ]
    )


class FailingComposer:
    async def compose(self, facts):
        raise RuntimeError("SOAP projection failed")


@pytest.mark.asyncio
async def test_needs_clarification_does_not_compose_soap():
    state = {
        "clinical_facts": _facts(),
        "extraction_status": "success",
        "workflow_status": "needs_clarification",
        "has_blocking_missing_fields": True,
        "errors": [],
    }

    result = await compose_soap_node(state)

    assert result["workflow_status"] == "needs_clarification"
    assert result["soap_output"] is None


@pytest.mark.asyncio
async def test_blocking_actionable_review_does_not_compose_soap():
    state = {
        "clinical_facts": _facts(),
        "extraction_status": "degraded",
        "workflow_status": "ready_for_soap",
        "has_blocking_missing_fields": False,
        "has_blocking_review_items": True,
        "errors": [],
    }

    result = await compose_soap_node(state)

    assert result["workflow_status"] == "needs_clarification"
    assert result["soap_output"] is None


@pytest.mark.asyncio
async def test_ready_for_soap_projects_facts_and_sets_ready_for_icd():
    state = {
        "clinical_facts": _facts(),
        "extraction_status": "success",
        "workflow_status": "ready_for_soap",
        "has_blocking_missing_fields": False,
        "errors": [],
    }

    result = await compose_soap_node(state)

    assert result["soap_output"].subjective[0].fact_ids == ["S1"]
    assert result["workflow_status"] == "ready_for_icd"


@pytest.mark.asyncio
async def test_composer_failure_does_not_create_soap_output():
    state = {
        "clinical_facts": _facts(),
        "extraction_status": "success",
        "workflow_status": "ready_for_soap",
        "has_blocking_missing_fields": False,
        "errors": ["previous warning"],
    }

    result = await compose_soap_node(state, composer=FailingComposer())

    assert result["soap_output"] is None
    assert result["workflow_status"] == "soap_failed"
    assert result["errors"] == [
        "previous warning",
        "Sinh SOAP thất bại: SOAP projection failed",
    ]
