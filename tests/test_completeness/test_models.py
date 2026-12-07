from pathlib import Path

import pytest
from pydantic import ValidationError

from src.completeness import (
    ActionableReviewDecision,
    EventCompletenessOutput,
    load_completeness_template,
)

TEMPLATE_PATH = Path(__file__).parents[2] / "config" / "completeness" / "general_outpatient.json"


def test_general_outpatient_template_preserves_rule_order():
    template = load_completeness_template(TEMPLATE_PATH)

    assert template.template_id == "general_outpatient_v2"
    assert [rule.field for rule in template.rules] == [
        "chief_complaint",
        "assessment",
        "plan",
        "allergy",
        "medication",
    ]


def test_event_completeness_rejects_inconsistent_ready_flag():
    with pytest.raises(ValidationError):
        EventCompletenessOutput(
            missing_fields=[],
            actionable_review_items=[],
            missing_field_diagnostics=[],
            has_blocking_missing_fields=False,
            has_blocking_review_items=False,
            ready_for_generation=False,
        )


def test_event_completeness_accepts_ready_state():
    result = EventCompletenessOutput(
        missing_fields=[],
        actionable_review_items=[],
        missing_field_diagnostics=[],
        has_blocking_missing_fields=False,
        has_blocking_review_items=False,
        ready_for_generation=True,
    )

    assert result.schema_version == "2.0"


def test_edit_review_decision_requires_structured_replacement():
    with pytest.raises(ValidationError, match="requires replacement"):
        ActionableReviewDecision(item_id="evt_1", action="edit")

    with pytest.raises(ValidationError, match="condition replacement requires"):
        ActionableReviewDecision(
            item_id="evt_1",
            action="edit",
            replacement={
                "event_type": "condition",
                "text": "viêm phổi",
                "polarity": "uncertain",
                "temporal_status": "active",
                "verification_status": "not_applicable",
            },
        )


def test_delete_review_decision_rejects_replacement():
    with pytest.raises(ValidationError, match="must not include replacement"):
        ActionableReviewDecision(
            item_id="evt_1",
            action="delete",
            replacement={
                "event_type": "condition",
                "text": "viêm phổi",
                "polarity": "affirmed",
                "temporal_status": "active",
                "verification_status": "confirmed",
            },
        )
