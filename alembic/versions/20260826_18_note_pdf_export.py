"""Audit signed-note PDF exports.

Revision ID: 20260826_18
Revises: 20260824_17
"""

import sqlalchemy as sa

from alembic import op

revision = "20260826_18"
down_revision = "20260824_17"
branch_labels = None
depends_on = None

PREVIOUS_ACTIONS = (
    "patient.create",
    "encounter.create",
    "agent.run",
    "note.edit",
    "note.delete",
    "icd.approve",
    "icd.reject",
    "note.sign",
    "auth.login_succeeded",
    "auth.login_failed",
    "auth.login_locked",
    "auth.logout",
    "auth.refresh_reuse_detected",
    "system.migration",
    "agent.guardrail.out_of_scope",
    "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection",
    "agent.guardrail.failure",
    "user.create",
    "user.activate",
    "user.deactivate",
    "user.delete",
    "encounter.delete",
    "patient.edit",
    "icd.add_manual",
    "transcript.speaker_mapping",
)
NEW_ACTIONS = ("note.export_pdf",)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid",
        "audit_logs",
        f"action IN ({_values(PREVIOUS_ACTIONS + NEW_ACTIONS)})",
    )


def downgrade() -> None:
    audit_rows = op.get_bind().scalar(sa.text("SELECT count(*) FROM audit_logs WHERE action = 'note.export_pdf'"))
    if audit_rows:
        raise RuntimeError("Cannot remove note.export_pdf while immutable audit rows use it")

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")
