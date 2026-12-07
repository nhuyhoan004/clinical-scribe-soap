from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from src.extraction.event_models import ClinicalEvent, EventExtractionIssue

ReviewSeverity = Literal["blocking", "warning"]
ReviewProfile = Literal["strict", "minimal"]

DEFAULT_REVIEW_PROFILE: ReviewProfile = "strict"

_BLOCKING_ISSUE_TYPES = frozenset(
    {
        "provenance_conflict",
        "assertion_conflict",
        "temporality_conflict",
        "modifier_not_grounded",
        "claim_quote_not_grounded",
        "claim_quote_incomplete",
        "antecedent_not_grounded",
        "antecedent_ambiguous",
        "antecedent_modifier_conflict",
        "safety_qualifier_missing",
        "semantic_contract_error",
    }
)

# Profile `minimal` keeps every reviewable event inside the draft and marks it,
# instead of removing it. Only one issue type still has to be withheld: a
# `semantic_contract_error` event breaks a structural invariant the SOAP
# composer enforces (`composer.py`: a plan-section fact must have
# temporality='planned'), so rendering it would fail the whole draft rather
# than flag one line.
_UNRENDERABLE_ISSUE_TYPES = frozenset({"semantic_contract_error"})


def event_review_severity(
    event: ClinicalEvent,
    issues: Sequence[EventExtractionIssue] = (),
    *,
    profile: ReviewProfile = DEFAULT_REVIEW_PROFILE,
) -> ReviewSeverity:
    """Return the shared projection/completeness decision for one review event.

    `blocking` means the event is withheld from the clinical facts, so it never
    reaches SOAP or ICD and is surfaced through the review checklist instead.
    `warning` means the event is projected and carries `review_status`.
    """

    issue_types = {issue.issue_type for issue in issues if issue.event_id == event.event_id}
    if profile == "minimal":
        return "blocking" if issue_types & _UNRENDERABLE_ISSUE_TYPES else "warning"

    if event.event_type in {"condition", "allergy"}:
        return "blocking"
    if event.event_type == "medication" and event.temporal_status == "planned":
        return "blocking"
    return "blocking" if issue_types & _BLOCKING_ISSUE_TYPES else "warning"


__all__ = [
    "DEFAULT_REVIEW_PROFILE",
    "ReviewProfile",
    "ReviewSeverity",
    "event_review_severity",
]
