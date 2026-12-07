from src.completeness.models import ActionableReviewItem, MissingField
from src.extraction.event_models import ClinicalEventsOutput, EventExtractionIssue, ReviewCandidate
from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult, ICDRetrievalMetadata, ICDSuggestion
from src.soap.models import SOAPOutput, SOAPSectionItem
from src.workflow.nodes.review import build_review_package_node


def _fact(fact_id: str, category: str, *, assessment_type: str | None = None) -> ClinicalFact:
    return ClinicalFact(
        fact_id=fact_id,
        category=category,
        concept=fact_id,
        text=fact_id,
        assertion="present",
        temporality="current",
        assessment_type=assessment_type,
        evidence=[
            FactEvidence(
                turn_index=0,
                quote=fact_id,
                source_span=SourceSpan(start=0, end=len(fact_id)),
            )
        ],
    )


def test_review_package_exposes_deterministic_uncertainty_warnings():
    facts = ClinicalFactsOutput(
        facts=[
            _fact("CC", "chief_complaint"),
            _fact("A", "assessment", assessment_type="working_diagnosis"),
            _fact("P", "plan"),
        ],
        status="degraded",
    )
    issues = [
        EventExtractionIssue(
            issue_type="normalized_quote_recovered",
            severity="warning",
            event_id="CC",
            message="Recovered quote.",
        ),
        EventExtractionIssue(
            issue_type="normalized_quote_recovered",
            severity="warning",
            event_id="A",
            message="Recovered another quote.",
        ),
    ]
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="A",
                assessment_type="working_diagnosis",
                query_concept="A",
                reason="Working diagnosis.",
            )
        ],
    )
    state = {
        "workflow_run_id": "run-1",
        "clinical_facts": facts,
        "extraction_status": "degraded",
        "event_extraction_issues": issues,
        "clinical_events": ClinicalEventsOutput(
            status="degraded",
            review_candidates=[
                ReviewCandidate(
                    review_id="rev_1",
                    turn_index=0,
                    evidence_quote="possible candidate",
                    event_type="condition",
                    polarity="uncertain",
                    temporal_status="active",
                    verification_status="working",
                    evidence_alignment="not_grounded",
                    criticality="review_sensitive",
                    reason="evidence_not_located",
                )
            ],
        ),
        "missing_fields": [
            MissingField(
                field="allergy",
                severity="warning",
                required_source="any",
                reason="Allergy not documented.",
                question_hint="Confirm allergies.",
            ),
            MissingField(
                field="chief_complaint",
                severity="blocking",
                required_source="any",
                reason="Chief complaint not documented.",
                question_hint="Confirm chief complaint.",
            ),
        ],
        "actionable_review_items": [
            ActionableReviewItem(
                item_id="evt_blocked",
                review_key="review_blocked",
                source_kind="event",
                event_id="evt_blocked",
                turn_index=1,
                quote="unsafe plan",
                reason="semantic_contract_error",
                severity="blocking",
                criticality="review_sensitive",
                related_field="plan",
                allowed_actions=["edit", "delete"],
                issue_types=["semantic_contract_error"],
                message="Plan temporality is invalid.",
            )
        ],
        "soap_output": SOAPOutput(
            subjective=[SOAPSectionItem(text="CC", fact_ids=["CC"])],
            objective=[],
            assessment=[SOAPSectionItem(text="A", fact_ids=["A"])],
            plan=[SOAPSectionItem(text="P", fact_ids=["P"])],
            disclaimer="Review required.",
        ),
        "icd_eligibility": eligibility,
        "icd_suggestions": [
            ICDSuggestion(
                record_id="J209",
                code="J20.9",
                title="Acute bronchitis",
                retrieval_score=1.0,
                score_kind="lexical",
                rank=1,
                assessment_fact_id="A",
                retriever="lexical_safety_fallback",
                provisional=True,
            )
        ],
        "icd_retrieval_status": "degraded",
        "icd_retrieval_metadata": ICDRetrievalMetadata(
            requested_retriever="stage_4_hybrid_rrf",
            effective_retriever="lexical_safety_fallback",
            dense_backend="unavailable",
            error="dense backend unavailable",
        ),
    }

    result = __import__("asyncio").run(build_review_package_node(state))

    package = result["review_package"]
    assert package.status == "pending_review"
    assert package.workflow_run_id == "run-1"
    assert package.clinical_fact_ids == ["CC", "A", "P"]
    assert package.review_candidates[0].review_id == "rev_1"
    assert [field.field for field in package.missing_field_warnings] == ["allergy", "chief_complaint"]
    assert [item.review_key for item in package.actionable_review_items] == ["review_blocked"]
    assert {warning.code for warning in package.review_warnings} == {
        "extraction_degraded",
        "missing_field_warning",
        "working_diagnosis_provisional",
        "icd_retrieval_degraded",
    }
    extraction_warnings = [warning for warning in package.review_warnings if warning.code == "extraction_degraded"]
    assert len(extraction_warnings) == 1
    assert "2 vấn đề cùng loại" in extraction_warnings[0].message
    assert result["workflow_status"] == "pending_review"


def test_review_package_requires_final_soap_and_eligibility_outputs():
    with __import__("pytest").raises(ValueError, match="gói review"):
        __import__("asyncio").run(
            build_review_package_node(
                {
                    "clinical_facts": ClinicalFactsOutput(facts=[_fact("CC", "chief_complaint")]),
                    "extraction_status": "success",
                    "soap_output": None,
                    "icd_eligibility": None,
                }
            )
        )
