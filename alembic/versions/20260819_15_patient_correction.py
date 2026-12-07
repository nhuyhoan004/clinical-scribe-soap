"""Sửa thông tin bệnh nhân có versioning (thay cho hướng "xoá PHI" của BL-046 cũ).

Revision ID: 20260819_15
Revises: 20260820_15

Hồ sơ y tế không được xoá — sửa sai là tạo bản mới đè lên bản cũ, giữ lại lịch
sử để tra được "ai sửa gì lúc nào" (đúng khuôn `note_versions`/`snapshot_note`
đã có cho note). Bảng `patient_versions` này làm đúng việc đó cho `patients`:
mỗi lần `PATCH /patients/{id}` snapshot lại giá trị TRƯỚC khi ghi đè.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260819_15"
# Revision identifiers are opaque Alembic keys, not sortable timestamps.
# `20260820_15` exists and is intentionally the direct parent; keep this ID
# stable because deployed databases may already store it in alembic_version.
down_revision = "20260820_15"
branch_labels = None
depends_on = None

PREVIOUS_ACTIONS = (
    "patient.create", "encounter.create", "agent.run", "note.edit", "note.delete",
    "icd.approve", "icd.reject", "note.sign", "auth.login_succeeded",
    "auth.login_failed", "auth.login_locked", "auth.logout",
    "auth.refresh_reuse_detected", "system.migration",
    "agent.guardrail.out_of_scope", "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection", "agent.guardrail.failure",
    "user.create", "user.activate", "user.deactivate", "user.delete",
    "encounter.delete",
)
NEW_ACTIONS = ("patient.edit",)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.create_table(
        "patient_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("patient_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("changed_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("change_reason", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_patient_versions"),
        sa.UniqueConstraint("patient_id", "version_number", name="uq_patient_versions_patient_version"),
        sa.ForeignKeyConstraint(
            ["patient_id"], ["patients.id"], name="fk_patient_versions_patient_id_patients", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_user_id"],
            ["users.id"],
            name="fk_patient_versions_changed_by_user_id_users",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_patient_versions_patient_id", "patient_versions", ["patient_id"])

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS + NEW_ACTIONS)})"
    )


def downgrade() -> None:
    count = op.get_bind().scalar(sa.text("SELECT count(*) FROM audit_logs WHERE action = 'patient.edit'"))
    if count:
        raise RuntimeError("Cannot remove patient.edit audit action while immutable audit rows use it")
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")

    op.drop_index("ix_patient_versions_patient_id", table_name="patient_versions")
    op.drop_table("patient_versions")
