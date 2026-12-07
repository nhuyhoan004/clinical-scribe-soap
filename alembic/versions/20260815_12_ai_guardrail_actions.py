"""Add PHI-free AI guardrail audit actions.

Revision ID: 20260815_12
Revises: 20260813_11
"""

import sqlalchemy as sa

from alembic import op

revision = "20260815_12"
down_revision = "20260813_11"
branch_labels = None
depends_on = None

PREVIOUS_ACTIONS = (
    "patient.create", "encounter.create", "agent.run", "note.edit", "note.delete",
    "icd.approve", "icd.reject", "note.sign", "auth.login_succeeded",
    "auth.login_failed", "auth.login_locked", "auth.logout",
    "auth.refresh_reuse_detected", "system.migration",
)
GUARDRAIL_ACTIONS = (
    "agent.guardrail.out_of_scope",
    "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection",
    "agent.guardrail.failure",
)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS + GUARDRAIL_ACTIONS)})"
    )


def downgrade() -> None:
    count = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM audit_logs WHERE action LIKE 'agent.guardrail.%'")
    )
    if count:
        raise RuntimeError("Cannot remove guardrail audit actions while immutable audit rows use them")
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")
