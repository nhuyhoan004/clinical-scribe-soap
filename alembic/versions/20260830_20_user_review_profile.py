"""Per-clinician review profile so the draft-review strictness is a real setting.

Revision ID: 20260830_20
Revises: 20260828_19
"""

import sqlalchemy as sa

from alembic import op

revision = "20260830_20"
down_revision = "20260828_19"
branch_labels = None
depends_on = None


# Danh sách chép cứng, không import từ src: migration phải chạy đúng như lúc nó
# được viết, kể cả sau khi enum trong mã nguồn dài thêm.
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
)
NEW_ACTIONS = ("user.review_profile",)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    # `strict` is the behaviour every existing account has been working under, so
    # backfilling it keeps signed and draft notes reading exactly as before.
    op.add_column(
        "users",
        sa.Column("review_profile", sa.String(16), nullable=False, server_default="strict"),
    )
    op.create_check_constraint(
        "review_profile_valid",
        "users",
        "review_profile IN ('strict', 'minimal')",
    )
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid",
        "audit_logs",
        f"action IN ({_values(PREVIOUS_ACTIONS + NEW_ACTIONS)})",
    )


def downgrade() -> None:
    rows = op.get_bind().scalar(sa.text("SELECT count(*) FROM audit_logs WHERE action = 'user.review_profile'"))
    if rows:
        raise RuntimeError("Cannot remove user.review_profile while immutable audit rows use it")

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")
    op.drop_constraint(op.f("ck_users_review_profile_valid"), "users", type_="check")
    op.drop_column("users", "review_profile")
