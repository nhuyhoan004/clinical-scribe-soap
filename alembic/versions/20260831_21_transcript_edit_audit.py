"""Audit clinician edits to a transcript utterance.

Revision ID: 20260831_21
Revises: 20260830_20
"""

import sqlalchemy as sa

from alembic import op

revision = "20260831_21"
down_revision = "20260830_20"
branch_labels = None
depends_on = None

# Chép cứng, không import từ src: migration phải chạy đúng như lúc nó được viết.
PREVIOUS_ACTIONS = (
    "patient.create",
    "encounter.create",
    "agent.run",
    "agent.guardrail.out_of_scope",
    "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection",
    "agent.guardrail.failure",
    "note.edit",
    "note.delete",
    "icd.approve",
    "icd.reject",
    "icd.add_manual",
    "note.sign",
    "note.export_pdf",
    "auth.login_succeeded",
    "auth.login_failed",
    "auth.login_locked",
    "auth.logout",
    "auth.refresh_reuse_detected",
    "system.migration",
    "user.create",
    "user.activate",
    "user.deactivate",
    "user.delete",
    "encounter.delete",
    "patient.edit",
    "transcript.speaker_mapping",
    "user.review_profile",
)
NEW_ACTIONS = ("transcript.edit",)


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
    rows = op.get_bind().scalar(sa.text("SELECT count(*) FROM audit_logs WHERE action = 'transcript.edit'"))
    if rows:
        raise RuntimeError("Cannot remove transcript.edit while immutable audit rows use it")

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")
