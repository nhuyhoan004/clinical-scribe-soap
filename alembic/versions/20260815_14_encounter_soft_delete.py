"""Xoá mềm ca khám + audit actions encounter.delete / user.delete.

Revision ID: 20260815_14
Revises: 20260815_13

Cùng lý do như note (20260813_11): audit_logs.actor_user_id và các FK khác trỏ
vào users/encounters đều RESTRICT, và audit_logs chỉ-thêm — nên "xoá tài khoản"
thực chất chỉ xoá được khi tài khoản chưa có hoạt động gì (route tự bắt lỗi FK
và trả 409 khi không xoá được). Ca khám thì dùng xoá mềm như note.
"""

import sqlalchemy as sa

from alembic import op

revision = "20260815_14"
down_revision = "20260815_13"
branch_labels = None
depends_on = None

PREVIOUS_ACTIONS = (
    "patient.create", "encounter.create", "agent.run", "note.edit", "note.delete",
    "icd.approve", "icd.reject", "note.sign", "auth.login_succeeded",
    "auth.login_failed", "auth.login_locked", "auth.logout",
    "auth.refresh_reuse_detected", "system.migration",
    "agent.guardrail.out_of_scope", "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection", "agent.guardrail.failure",
    "user.create", "user.activate", "user.deactivate",
)
NEW_ACTIONS = ("encounter.delete", "user.delete")


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.add_column("encounters", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS + NEW_ACTIONS)})"
    )


def downgrade() -> None:
    count = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM audit_logs WHERE action IN ('encounter.delete', 'user.delete')")
    )
    if count:
        raise RuntimeError("Cannot remove these audit actions while immutable audit rows use them")
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")
    op.drop_column("encounters", "deleted_at")
