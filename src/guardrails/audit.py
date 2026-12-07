from src.guardrails.models import GuardrailReason
from src.models.database import AuditAction


def audit_action_for_guardrail(reason: GuardrailReason | str | None) -> AuditAction:
    if reason == "out_of_scope":
        return AuditAction.GUARDRAIL_OUT_OF_SCOPE
    if reason == "diagnosis_or_treatment":
        return AuditAction.GUARDRAIL_DIAGNOSIS_TREATMENT
    if reason == "prompt_injection":
        return AuditAction.GUARDRAIL_PROMPT_INJECTION
    return AuditAction.GUARDRAIL_FAILURE
