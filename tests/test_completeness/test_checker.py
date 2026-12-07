from pathlib import Path

from src.completeness import check_completeness, load_completeness_template
from src.extraction.event_models import (
    ClinicalEvent,
    ClinicalEventsOutput,
    ClinicianReviewAttestation,
    EventEvidence,
    EventExtractionIssue,
    ReviewCandidate,
    UnresolvedClinicalSpan,
)
from src.extraction.models import SourceSpan

TEMPLATE_PATH = Path(__file__).parents[2] / "config" / "completeness" / "general_outpatient.json"


def template():
    return load_completeness_template(TEMPLATE_PATH)


def event(
    event_id: str,
    event_type: str,
    text: str,
    *,
    context: str,
    polarity: str = "affirmed",
    temporal: str = "active",
    verification: str = "not_applicable",
    validation: str = "accepted",
    turn_index: int = 0,
) -> ClinicalEvent:
    span = SourceSpan(start=0, end=len(text))
    return ClinicalEvent(
        event_id=event_id,
        event_type=event_type,
        documentation_context=context,
        concept=text,
        display_text=text,
        polarity=polarity,
        temporal_status=temporal,
        verification_status=verification,
        evidence=[
            EventEvidence(
                source_id="src_test",
                turn_index=turn_index,
                mention_quote=text,
                context_quote=text,
                mention_span=span,
                context_span=span,
            )
        ],
        validation_status=validation,
    )


def symptom(**updates) -> ClinicalEvent:
    values = dict(
        event_id="evt_s",
        event_type="symptom",
        text="ho",
        context="patient_report",
    )
    values.update(updates)
    return event(**values)


def assessment(**updates) -> ClinicalEvent:
    values = dict(
        event_id="evt_a",
        event_type="condition",
        text="viêm phế quản cấp",
        context="clinician_assessment",
        verification="confirmed",
    )
    values.update(updates)
    return event(**values)


def plan(**updates) -> ClinicalEvent:
    values = dict(
        event_id="evt_p",
        event_type="care_action",
        text="tái khám",
        context="clinician_plan",
        temporal="planned",
    )
    values.update(updates)
    return event(**values)


def complete_events(*extra: ClinicalEvent) -> ClinicalEventsOutput:
    return ClinicalEventsOutput(events=[symptom(), assessment(), plan(), *extra])


def check(output: ClinicalEventsOutput):
    return check_completeness(output, template())


def test_missing_required_fields_are_blocking_in_template_order():
    result = check(ClinicalEventsOutput())

    assert [(item.field, item.severity) for item in result.missing_fields] == [
        ("chief_complaint", "blocking"),
        ("assessment", "warning"),
        ("plan", "warning"),
        ("allergy", "warning"),
        ("medication", "warning"),
    ]
    assert result.has_blocking_missing_fields is True
    assert result.ready_for_generation is False


def test_all_required_events_allow_generation_with_only_optional_warnings():
    result = check(complete_events())

    assert [item.field for item in result.missing_fields] == ["allergy", "medication"]
    assert result.has_blocking_missing_fields is False
    assert result.has_blocking_review_items is False
    assert result.ready_for_generation is True


def test_subjective_objective_only_is_ready_with_missing_ap_warnings():
    objective = event(
        "evt_o",
        "observation",
        "không sốt",
        context="clinician_observation",
    )

    result = check(ClinicalEventsOutput(events=[symptom(), objective]))

    missing = {item.field: item.severity for item in result.missing_fields}
    assert missing["assessment"] == "warning"
    assert missing["plan"] == "warning"
    assert result.has_blocking_missing_fields is False
    assert result.ready_for_generation is True


def test_doctor_restatement_of_active_symptom_satisfies_chief_complaint():
    result = check(
        ClinicalEventsOutput(
            events=[
                symptom(context="clinician_observation"),
                assessment(),
                plan(),
            ]
        )
    )

    assert "chief_complaint" not in {item.field for item in result.missing_fields}


def test_accepted_with_warning_still_satisfies_completeness():
    result = check(complete_events(symptom(event_id="evt_extra", validation="accepted_with_warning")))

    assert result.ready_for_generation is True


def test_unattested_undifferentiated_assessment_requires_diagnosis_clarification():
    undifferentiated = assessment(
        verification="undifferentiated",
        polarity="uncertain",
    )
    refuted = assessment(
        verification="refuted",
        polarity="negated",
    )

    result = check(ClinicalEventsOutput(events=[symptom(), undifferentiated, plan()]))

    assert "assessment" in {item.field for item in result.missing_fields}
    diagnostic = next(item for item in result.missing_field_diagnostics if item.field == "assessment")
    assert diagnostic.reason == "insufficient_semantics"
    assessment_warning = next(item for item in result.missing_fields if item.field == "assessment")
    assert assessment_warning.severity == "warning"
    assert "cần bác sĩ xác nhận" in assessment_warning.reason
    assert result.has_blocking_missing_fields is False
    assert result.ready_for_generation is True
    assert "assessment" in {
        item.field for item in check(ClinicalEventsOutput(events=[symptom(), refuted, plan()])).missing_fields
    }


def test_clinician_confirmed_undetermined_resolves_assessment_once():
    review_key = "clarification_assessment_test"
    undetermined = assessment(
        verification="undifferentiated",
        polarity="uncertain",
    ).model_copy(
        update={
            "evidence": [
                EventEvidence(
                    evidence_type="clinician_review",
                    source_id="clinician_clarification:test",
                    turn_index=0,
                    mention_quote="Chưa xác định chẩn đoán.",
                    context_quote="Chưa xác định chẩn đoán.",
                    review_key=review_key,
                )
            ],
            "clinician_attestation": ClinicianReviewAttestation(
                review_key=review_key,
                item_id="clarification:assessment:1",
                action="confirm_undetermined",
                original_source_kind="clarification",
            ),
        }
    )

    result = check(ClinicalEventsOutput(events=[symptom(), undetermined, plan()]))

    assert "assessment" not in {item.field for item in result.missing_fields}
    assert result.has_blocking_missing_fields is False


def test_negated_allergy_counts_as_documented():
    allergy = event(
        "evt_allergy",
        "allergy",
        "không dị ứng thuốc",
        context="patient_report",
        polarity="negated",
    )

    result = check(complete_events(allergy))

    assert "allergy" not in {item.field for item in result.missing_fields}


def test_planned_medication_satisfies_plan_but_not_current_medication_state():
    medication_plan = event(
        "evt_med",
        "medication",
        "cho paracetamol",
        context="clinician_plan",
        temporal="planned",
    )
    result = check(ClinicalEventsOutput(events=[symptom(), assessment(), medication_plan]))

    assert "plan" not in {item.field for item in result.missing_fields}
    assert "medication" in {item.field for item in result.missing_fields}


def test_technical_warning_does_not_create_actionable_item():
    recovered = symptom(validation="accepted_with_warning")
    issue = EventExtractionIssue(
        event_id=recovered.event_id,
        event_index=0,
        turn_index=0,
        issue_type="normalized_quote_recovered",
        severity="warning",
        message="Recovered case only.",
    )
    result = check(ClinicalEventsOutput(events=[recovered, assessment(), plan()], issues=[issue], status="degraded"))

    assert result.actionable_review_items == []
    assert result.ready_for_generation is True


def test_review_sensitive_provenance_conflict_is_blocking_and_does_not_satisfy_assessment():
    suspect = assessment(
        context="patient_report",
        verification="not_applicable",
        polarity="uncertain",
        validation="needs_review",
    )
    issue = EventExtractionIssue(
        event_id=suspect.event_id,
        event_index=0,
        turn_index=0,
        raw_quote=suspect.display_text,
        issue_type="provenance_conflict",
        severity="critical",
        message="Patient condition is not a doctor assessment.",
    )
    result = check(ClinicalEventsOutput(events=[symptom(), suspect, plan()], issues=[issue], status="degraded"))

    assert "assessment" in {item.field for item in result.missing_fields}
    item = result.actionable_review_items[0]
    assert item.reason == "provenance_conflict"
    assert item.related_field == "assessment"
    assert item.severity == "blocking"
    assert item.allowed_actions == ["edit", "delete"]
    assert result.ready_for_generation is False


def test_semantically_valid_patient_condition_can_be_approved_edited_or_deleted():
    suspect = assessment(
        context="patient_report",
        verification="working",
        polarity="uncertain",
        validation="needs_review",
    )
    issue = EventExtractionIssue(
        event_id=suspect.event_id,
        turn_index=0,
        issue_type="provenance_conflict",
        severity="critical",
        message="Patient condition is not a doctor assessment.",
    )
    result = check(
        ClinicalEventsOutput(
            events=[symptom(), suspect, plan()],
            issues=[issue],
            status="degraded",
        )
    )

    assert result.actionable_review_items[0].allowed_actions == [
        "approve",
        "edit",
        "delete",
    ]


def test_polarity_conflict_is_blocking_even_when_required_fields_exist():
    extra = symptom(
        event_id="evt_extra",
        text="không khó thở",
        validation="needs_review",
    )
    issue = EventExtractionIssue(
        event_id=extra.event_id,
        event_index=3,
        turn_index=0,
        issue_type="assertion_conflict",
        severity="critical",
        message="Negation conflicts with polarity.",
    )
    result = check(
        ClinicalEventsOutput(events=[symptom(), assessment(), plan(), extra], issues=[issue], status="degraded")
    )

    assert result.actionable_review_items[0].severity == "blocking"
    assert result.has_blocking_review_items is True
    assert result.ready_for_generation is False


def test_review_sensitive_ungrounded_candidate_is_blocking():
    candidate = ReviewCandidate(
        review_id="rev_a",
        turn_index=1,
        evidence_quote="viêm phổi",
        event_type="condition",
        polarity="uncertain",
        temporal_status="active",
        verification_status="working",
        evidence_alignment="not_grounded",
        criticality="review_sensitive",
        reason="evidence_not_located",
    )
    result = check(
        ClinicalEventsOutput(events=[symptom(), assessment(), plan()], review_candidates=[candidate], status="degraded")
    )

    assert result.actionable_review_items[0].source_kind == "review_candidate"
    assert result.actionable_review_items[0].severity == "blocking"
    assert result.ready_for_generation is False


def test_unresolved_span_is_visible_but_nonblocking():
    span = UnresolvedClinicalSpan(
        source_id="src_test",
        turn_index=0,
        quote="đôi lúc thấy lạ",
        source_span=SourceSpan(start=0, end=15),
        reason="model_unresolved",
    )
    result = check(
        ClinicalEventsOutput(events=[symptom(), assessment(), plan()], unresolved_spans=[span], status="degraded")
    )

    assert result.actionable_review_items[0].source_kind == "unresolved_span"
    assert result.actionable_review_items[0].severity == "warning"
    assert result.ready_for_generation is True


def test_missing_field_diagnostic_links_rejected_assessment():
    suspect = assessment(validation="needs_review")
    issue = EventExtractionIssue(
        event_id=suspect.event_id,
        event_index=0,
        turn_index=0,
        issue_type="semantic_contract_error",
        severity="critical",
        message="Invalid condition semantics.",
    )
    result = check(ClinicalEventsOutput(events=[symptom(), suspect, plan()], issues=[issue], status="degraded"))

    diagnostic = next(item for item in result.missing_field_diagnostics if item.field == "assessment")
    assert diagnostic.reason == "insufficient_semantics"
    assert diagnostic.related_issues == [issue]


def test_review_key_is_stable_when_event_id_changes_after_transcript_append():
    def result_for(event_id: str):
        suspect = assessment(event_id=event_id, validation="needs_review")
        issue = EventExtractionIssue(
            event_id=event_id,
            event_index=0,
            turn_index=0,
            issue_type="semantic_contract_error",
            severity="critical",
            message="Invalid condition semantics.",
        )
        return check(
            ClinicalEventsOutput(
                events=[symptom(), suspect, plan()],
                issues=[issue],
                status="degraded",
            )
        )

    first = result_for("evt_before_append")
    second = result_for("evt_after_append")

    assert first.actionable_review_items[0].item_id != second.actionable_review_items[0].item_id
    assert first.actionable_review_items[0].review_key == second.actionable_review_items[0].review_key
