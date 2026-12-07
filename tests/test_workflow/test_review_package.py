import pytest
from pydantic import ValidationError

from src.workflow.review import ReviewDecision


def test_review_decision_accepts_only_explicit_external_actions():
    assert ReviewDecision(action="approve").action == "approve"
    assert ReviewDecision(action="request_revision", comment="Please verify plan.").comment

    with pytest.raises(ValidationError):
        ReviewDecision(action="approved")


def test_review_decision_does_not_default_to_approval():
    with pytest.raises(ValidationError):
        ReviewDecision()
