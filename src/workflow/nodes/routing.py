from __future__ import annotations

from src.extraction.downstream_projection import project_events_for_downstream
from src.extraction.event_models import ClinicalEventsOutput
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE
from src.workflow.nodes.clarification import materialize_native_clarification_events
from src.workflow.state import ClinicalNoteState


def _events_from_state(value: object) -> ClinicalEventsOutput | None:
    if isinstance(value, ClinicalEventsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalEventsOutput.model_validate(value)
    return None


async def route_clinical_events_node(state: ClinicalNoteState) -> dict:
    """Create the sole downstream/SOAP projection from canonical events.

    Structured clinician clarification is materialized immediately before the
    projection.  Every consumer after this node therefore sees the same event
    revision and the same fact/category mapping.
    """

    events_output = _events_from_state(state.get("clinical_events"))
    if state.get("extraction_status") == "failed" or events_output is None or events_output.status == "failed":
        return {
            "clinical_facts": None,
            "workflow_status": "extraction_failed",
        }

    events_output = materialize_native_clarification_events(
        events_output,
        state.get("clarification_history", []),
    )
    facts_output = project_events_for_downstream(
        events_output,
        profile=state.get("review_profile") or DEFAULT_REVIEW_PROFILE,
    )
    return {
        "clinical_events": events_output,
        "clinical_facts": facts_output,
        "event_extraction_issues": events_output.issues,
        "extraction_status": events_output.status,
        "workflow_status": "facts_routed",
    }


__all__ = ["route_clinical_events_node"]
