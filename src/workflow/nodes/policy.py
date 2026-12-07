from __future__ import annotations

from src.guardrails.policy import AIPurposePolicy
from src.workflow.state import ClinicalNoteState


async def enforce_transcript_policy_node(
    state: ClinicalNoteState,
    *,
    policy: AIPurposePolicy,
) -> dict:
    decision = await policy.evaluate(
        state.get("transcript", ""),
        purpose="clinical_note_pipeline",
        safety_identifier=state.get("safety_identifier"),
    )
    if decision.allowed:
        return {"guardrail_decision": decision, "workflow_status": "processing"}
    return {
        "guardrail_decision": decision,
        "workflow_status": "policy_review_required",
        "ready_for_generation": False,
    }


__all__ = ["enforce_transcript_policy_node"]
