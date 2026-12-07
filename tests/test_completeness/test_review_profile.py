"""Nhánh `minimal` của review profile.

Profile `strict` là hành vi đã ship và được các test hiện có khoá lại; ở đây chỉ
kiểm nhánh `minimal`, cộng một cặp so sánh trực tiếp để chứng minh hai profile
thật sự khác nhau ở đúng chỗ mong đợi.
"""

from pathlib import Path

from src.completeness import check_completeness, load_completeness_template
from src.extraction.downstream_projection import project_events_for_downstream
from src.extraction.event_models import ClinicalEventsOutput, EventExtractionIssue
from src.extraction.review_policy import event_review_severity
from tests.test_completeness.test_checker import assessment, plan, symptom, template

MINIMAL_TEMPLATE_PATH = Path(__file__).parents[2] / "config" / "completeness" / "general_outpatient_minimal.json"


def minimal_template():
    return load_completeness_template(MINIMAL_TEMPLATE_PATH)


def issue(event_id: str, issue_type: str) -> EventExtractionIssue:
    return EventExtractionIssue(
        event_id=event_id,
        event_index=0,
        turn_index=0,
        raw_quote="q",
        issue_type=issue_type,
        severity="critical",
        message="test",
    )


# ---- severity ----------------------------------------------------------------


def test_minimal_keeps_reviewable_condition_as_warning_while_strict_blocks():
    suspect = assessment(validation="needs_review")

    assert event_review_severity(suspect, [], profile="strict") == "blocking"
    assert event_review_severity(suspect, [], profile="minimal") == "warning"


def test_minimal_keeps_planned_medication_without_dose_as_warning():
    medication = plan(
        event_id="evt_m",
        event_type="medication",
        text="kháng sinh macrolid",
        validation="needs_review",
    )
    issues = [issue("evt_m", "safety_qualifier_missing")]

    assert event_review_severity(medication, issues, profile="strict") == "blocking"
    assert event_review_severity(medication, issues, profile="minimal") == "warning"


def test_minimal_still_blocks_semantic_contract_error():
    """Composer không render nổi loại này — giữ lại là hỏng cả bản nháp, không phải hỏng một dòng."""

    broken = plan(event_id="evt_x", validation="needs_review")
    issues = [issue("evt_x", "semantic_contract_error")]

    assert event_review_severity(broken, issues, profile="minimal") == "blocking"


def test_minimal_does_not_block_grounding_precision_issues():
    extra = symptom(event_id="evt_g", validation="needs_review")
    for issue_type in ("modifier_not_grounded", "claim_quote_incomplete", "antecedent_ambiguous"):
        assert event_review_severity(extra, [issue(extra.event_id, issue_type)], profile="minimal") == "warning"


# ---- projection --------------------------------------------------------------


def test_minimal_projects_reviewable_event_into_facts_with_marker():
    suspect = assessment(validation="needs_review")
    output = ClinicalEventsOutput(events=[symptom(), suspect, plan()], status="degraded")

    strict = project_events_for_downstream(output, profile="strict")
    minimal = project_events_for_downstream(output, profile="minimal")

    assert suspect.event_id not in {fact.fact_id for fact in strict.facts}
    marked = next(fact for fact in minimal.facts if fact.fact_id == suspect.event_id)
    assert marked.review_status == "warning_review"


def test_minimal_withholds_only_the_unrenderable_event():
    broken = plan(event_id="evt_x", validation="needs_review")
    output = ClinicalEventsOutput(
        events=[symptom(), assessment(validation="needs_review"), broken],
        issues=[issue("evt_x", "semantic_contract_error")],
        status="degraded",
    )

    facts = project_events_for_downstream(output, profile="minimal")

    assert "evt_x" not in {fact.fact_id for fact in facts.facts}
    assert {"evt_s", "evt_a"} <= {fact.fact_id for fact in facts.facts}


# ---- completeness ------------------------------------------------------------


def test_minimal_downgrades_a_reviewable_condition_to_a_non_blocking_item():
    """Item vẫn được tạo để truy vết, nhưng ở mức `warning`.

    Đây là điều kiện `_review_checklist_items` lọc theo: chỉ item `blocking` mới
    thành dòng checklist, vì chỉ chúng mới là nội dung bị giữ ngoài bản nháp.
    """

    output = ClinicalEventsOutput(events=[symptom(), assessment(validation="needs_review"), plan()], status="degraded")

    strict = check_completeness(output, template(), profile="strict")
    minimal = check_completeness(output, minimal_template(), profile="minimal")

    assert strict.has_blocking_review_items is True
    assert [item.severity for item in minimal.actionable_review_items] == ["warning"]
    assert minimal.has_blocking_review_items is False
    assert minimal.ready_for_generation is True


def test_minimal_template_asks_only_about_assessment_and_plan():
    """Không có chẩn đoán lẫn chỉ định: đúng hai câu hỏi, và cả hai đều không chặn."""

    output = ClinicalEventsOutput(events=[symptom()])

    result = check_completeness(output, minimal_template(), profile="minimal")

    assert [item.field for item in result.missing_fields] == ["assessment", "plan"]
    assert {item.severity for item in result.missing_fields} == {"warning"}
    assert result.has_blocking_missing_fields is False
    assert result.ready_for_generation is True


def test_minimal_template_stays_silent_when_assessment_and_plan_exist():
    output = ClinicalEventsOutput(events=[symptom(), assessment(), plan()])

    assert check_completeness(output, minimal_template(), profile="minimal").missing_fields == []


def test_missing_chief_complaint_no_longer_blocks_under_minimal():
    """Ở strict, thiếu chief_complaint là blocking và chặn sinh bản nháp."""

    output = ClinicalEventsOutput(events=[assessment(), plan()])

    strict = check_completeness(output, template(), profile="strict")
    minimal = check_completeness(output, minimal_template(), profile="minimal")

    assert strict.has_blocking_missing_fields is True
    assert minimal.has_blocking_missing_fields is False
    assert "chief_complaint" not in {item.field for item in minimal.missing_fields}
