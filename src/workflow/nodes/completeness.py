from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from src.completeness import (
    DEFAULT_TEMPLATE_PATH,
    EventCompletenessOutput,
    check_completeness,
    format_clarification_questions,
    load_completeness_template,
)
from src.completeness.models import CompletenessTemplate
from src.extraction.event_models import ClinicalEventsOutput
from src.extraction.models import ClinicalFactsOutput
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE
from src.workflow.state import ClinicalNoteState


def _events_from_state(value: object) -> ClinicalEventsOutput | None:
    if isinstance(value, ClinicalEventsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalEventsOutput.model_validate(value)
    return None


def _facts_from_state(value: object) -> ClinicalFactsOutput | None:
    if isinstance(value, ClinicalFactsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalFactsOutput.model_validate(value)
    return None


async def detect_missing_fields_node(
    state: ClinicalNoteState,
    *,
    template: CompletenessTemplate | None = None,
    template_path: str | Path | None = None,
    completeness_checker: Callable[
        [ClinicalEventsOutput, CompletenessTemplate],
        EventCompletenessOutput,
    ]
    | None = None,
) -> dict:
    """Run native event completeness and select only actionable review items."""

    events_output = _events_from_state(state.get("clinical_events"))
    if state.get("extraction_status") == "failed" or events_output is None or events_output.status == "failed":
        return {"workflow_status": "extraction_failed"}

    facts_output = _facts_from_state(state.get("clinical_facts"))
    if facts_output is None:
        raise ValueError("Completeness requires facts from the canonical SOAP-routing stage.")

    completeness_template = template or load_completeness_template(template_path or DEFAULT_TEMPLATE_PATH)
    profile = state.get("review_profile") or DEFAULT_REVIEW_PROFILE
    checker = completeness_checker or check_completeness
    # An injected checker keeps the two-argument test contract; only the
    # canonical checker is profile-aware.
    result = (
        check_completeness(events_output, completeness_template, profile=profile)
        if checker is check_completeness
        else checker(events_output, completeness_template)
    )
    workflow_status = "ready_for_soap" if result.ready_for_generation else "needs_clarification"
    return {
        "clinical_events": events_output,
        "clinical_facts": facts_output,
        "event_extraction_issues": events_output.issues,
        "extraction_status": events_output.status,
        "completeness_output": result,
        "missing_fields": result.missing_fields,
        "has_blocking_missing_fields": result.has_blocking_missing_fields,
        "missing_field_diagnostics": result.missing_field_diagnostics,
        "actionable_review_items": result.actionable_review_items,
        "has_blocking_review_items": result.has_blocking_review_items,
        "ready_for_generation": result.ready_for_generation,
        "workflow_status": workflow_status,
    }


async def generate_clarification_questions_node(state: ClinicalNoteState) -> dict:
    """Create questions only for missing fields; review actions use their own explicit contract."""

    raw_result = state.get("completeness_output")
    if isinstance(raw_result, EventCompletenessOutput):
        result = raw_result
    elif isinstance(raw_result, dict):
        result = EventCompletenessOutput.model_validate(raw_result)
    else:
        raise ValueError("Clarification requires canonical completeness output.")

    questions = format_clarification_questions(result)
    return {
        "clarification_questions": questions,
        "workflow_status": "needs_clarification" if questions else "ready_for_soap",
    }
