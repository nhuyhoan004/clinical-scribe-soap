from __future__ import annotations

import inspect

from src.extraction.downstream_projection import event_to_soap_section
from src.extraction.event_models import ClinicalEventsOutput
from src.extraction.models import ClinicalFactsOutput
from src.soap import HybridSOAPComposer, SOAPComposer, SOAPComposerError, SOAPRenderContext
from src.soap.models import SOAPOutput, SOAPSectionStatus
from src.workflow.state import ClinicalNoteState


def _facts_from_state(value: object) -> ClinicalFactsOutput | None:
    if isinstance(value, ClinicalFactsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalFactsOutput.model_validate(value)
    return None


def _events_from_state(value: object) -> ClinicalEventsOutput | None:
    if isinstance(value, ClinicalEventsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalEventsOutput.model_validate(value)
    return None


def _attach_section_status(state: ClinicalNoteState, soap_output: SOAPOutput) -> SOAPOutput:
    facts_output = _facts_from_state(state.get("clinical_facts"))
    facts = facts_output.facts if facts_output else []
    fact_ids = {fact.fact_id for fact in facts}
    warning_ids = {fact.fact_id for fact in facts if fact.review_status == "warning_review"}
    events_output = _events_from_state(state.get("clinical_events"))
    events = events_output.events if events_output else []
    sections = ("subjective", "objective", "assessment", "plan")
    excluded_by_section = {section: [] for section in sections}
    for event in events:
        if event.event_id not in fact_ids:
            excluded_by_section[event_to_soap_section(event)].append(event.event_id)
    warning_by_section = {section: [] for section in sections}
    for section in sections:
        for item in getattr(soap_output, section):
            warning_by_section[section].extend(fact_id for fact_id in item.fact_ids if fact_id in warning_ids)
    statuses = {
        section: SOAPSectionStatus(
            status=(
                "partial" if excluded_by_section[section] else "warning" if warning_by_section[section] else "complete"
            ),
            excluded_event_ids=excluded_by_section[section],
            warning_event_ids=list(dict.fromkeys(warning_by_section[section])),
        )
        for section in sections
    }
    return soap_output.model_copy(update={"section_status": statuses})


def _context_from_state(value: object) -> SOAPRenderContext | None:
    if isinstance(value, SOAPRenderContext):
        return value
    if isinstance(value, dict):
        return SOAPRenderContext.model_validate(value)
    return None


def _composer_context_kwargs(composer: object, state: ClinicalNoteState) -> dict[str, object]:
    """Pass new context fields without breaking an injected legacy composer."""

    try:
        parameters = inspect.signature(composer.compose).parameters
    except (AttributeError, TypeError, ValueError):
        return {}
    accepts_kwargs = any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values())
    kwargs: dict[str, object] = {}
    if accepts_kwargs or "context" in parameters:
        kwargs["context"] = _context_from_state(state.get("soap_context"))
    if accepts_kwargs or "safety_identifier" in parameters:
        kwargs["safety_identifier"] = state.get("safety_identifier")
    return kwargs


def _failed_patch(state: ClinicalNoteState, message: str) -> dict:
    detail = message.removeprefix("Sinh SOAP thất bại: ")
    errors = [*state.get("errors", []), f"Sinh SOAP thất bại: {detail}"]
    return {
        "soap_output": None,
        "workflow_status": "soap_failed",
        "errors": errors,
    }


async def compose_soap_node(
    state: ClinicalNoteState,
    *,
    composer: SOAPComposer | HybridSOAPComposer | None = None,
) -> dict:
    """Generate canonical structured SOAP after completeness has passed."""

    if (
        state.get("workflow_status") == "needs_clarification"
        or state.get("has_blocking_missing_fields")
        or state.get("has_blocking_review_items")
    ):
        return {
            "soap_output": None,
            "workflow_status": "needs_clarification",
        }

    facts_output = _facts_from_state(state.get("clinical_facts"))
    if state.get("extraction_status") == "failed" or facts_output is None or facts_output.status == "failed":
        return _failed_patch(state, "không có sự kiện lâm sàng đã kiểm chứng")

    try:
        active_composer = composer or SOAPComposer()
        soap_output = await active_composer.compose(
            facts_output,
            **_composer_context_kwargs(active_composer, state),
        )
    except SOAPComposerError as error:
        return _failed_patch(state, str(error))
    except Exception as error:
        return _failed_patch(state, str(error))

    soap_output = _attach_section_status(state, soap_output)
    return {
        "soap_output": soap_output,
        "workflow_status": "ready_for_icd",
    }


async def compose_safe_partial_soap_node(
    state: ClinicalNoteState,
    *,
    composer: SOAPComposer | HybridSOAPComposer | None = None,
) -> dict:
    """Compose a draft from usable facts while preserving excluded-event status.

    Completeness has projected accepted facts plus routine warning-review events,
    while excluding blocking events. ICD eligibility is evaluated later from the
    same safe projection, never from excluded events.
    """

    facts_output = _facts_from_state(state.get("clinical_facts"))
    if state.get("extraction_status") == "failed" or facts_output is None or facts_output.status == "failed":
        return _failed_patch(state, "không có sự kiện lâm sàng đã kiểm chứng")
    if not facts_output.facts:
        return {
            "soap_output": None,
            "workflow_status": "no_usable_facts",
            "errors": [
                *state.get("errors", []),
                "Không có dữ kiện đủ an toàn để tạo bản nháp",
            ],
        }

    try:
        active_composer = composer or SOAPComposer()
        soap_output = await active_composer.compose(
            facts_output,
            **_composer_context_kwargs(active_composer, state),
        )
    except Exception as error:
        return _failed_patch(state, f"safe partial: {type(error).__name__}")

    soap_output = _attach_section_status(state, soap_output)
    return {
        "soap_output": soap_output,
        "workflow_status": "ready_for_icd",
    }
