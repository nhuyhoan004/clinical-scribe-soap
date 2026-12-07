from __future__ import annotations

from src.extraction.extractor import ClinicalEventExtractor, StructuredEventLLM, extract_clinical_events
from src.workflow.nodes.normalize import _normalization_from_state
from src.workflow.state import ClinicalNoteState


async def extract_clinical_events_node(
    state: ClinicalNoteState,
    *,
    extractor: ClinicalEventExtractor | None = None,
    gateway: StructuredEventLLM | None = None,
) -> dict:
    """Extract and clinically normalize canonical events.

    SOAP routing is deliberately performed by ``route_clinical_events_node``.
    Keeping that projection out of extraction gives the workflow one canonical
    routing boundary and prevents stale facts after clinician clarification.
    """

    normalization = _normalization_from_state(state)
    if extractor is not None:
        if isinstance(extractor, ClinicalEventExtractor):
            result = await extractor.extract(
                state.get("transcript", ""),
                normalization=normalization,
                safety_identifier=state.get("safety_identifier"),
            )
        else:
            result = await extractor.extract(
                state.get("transcript", ""),
                normalization=normalization,
            )
    else:
        result = await extract_clinical_events(
            state.get("transcript", ""),
            normalization=normalization,
            gateway=gateway,
        )
    errors = state.get("errors", [])
    if result.status == "failed":
        errors = [
            *errors,
            *[f"Trích xuất sự kiện lâm sàng thất bại: {issue.message}" for issue in result.issues],
        ]
    return {
        "clinical_events": result,
        "event_extraction_issues": result.issues,
        "extraction_schema_version": result.schema_version,
        "extraction_status": result.status,
        "workflow_status": "extraction_failed" if result.status == "failed" else "facts_extracted",
        "errors": errors,
    }


__all__ = ["extract_clinical_events_node"]
