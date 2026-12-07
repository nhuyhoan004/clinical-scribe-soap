"""Bác sĩ tự thêm mã ICD vào note (BL-023).

Revision ID: 20260822_16
Revises: 20260819_15

`note_icd_suggestions` trước giờ chỉ chứa mã do AI gợi ý. Không có gì phân
biệt nguồn gốc — trộn chung mã bác sĩ tự nhập vào cùng bảng sẽ làm sai số đo
precision/recall của bộ truy xuất (mã người nhập bị tính nhầm thành kết quả
AI) và mất dấu vết cho grounding/truy vết (BL-025, ký duyệt khoá note).

`retrieval_mode` hiện chỉ nhận 4 giá trị của các đường AI
(`hybrid | trusted_lexical_exact | lexical_only | legacy_unknown`) — insert
mã thêm tay sẽ vỡ CHECK constraint nếu không nới thêm `'manual'`.
"""

import sqlalchemy as sa

from alembic import op

revision = "20260822_16"
down_revision = "20260819_15"
branch_labels = None
depends_on = None

# Bản sao của `AuditAction` tại thời điểm migration này — xem giải thích ở
# `20260819_15`: CHECK constraint không đọc được Python enum lúc chạy DDL, và
# migration cũ không được sửa lại theo enum hiện tại (enum có thể đổi tiếp).
PREVIOUS_ACTIONS = (
    "patient.create", "encounter.create", "agent.run", "note.edit", "note.delete",
    "icd.approve", "icd.reject", "note.sign", "auth.login_succeeded",
    "auth.login_failed", "auth.login_locked", "auth.logout",
    "auth.refresh_reuse_detected", "system.migration",
    "agent.guardrail.out_of_scope", "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection", "agent.guardrail.failure",
    "user.create", "user.activate", "user.deactivate", "user.delete",
    "encounter.delete", "patient.edit",
)
NEW_ACTIONS = ("icd.add_manual",)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.add_column(
        "note_icd_suggestions",
        sa.Column("source", sa.String(32), server_default="ai_suggested", nullable=False),
    )
    op.create_check_constraint(
        "source_valid", "note_icd_suggestions", "source IN ('ai_suggested', 'clinician_added')"
    )

    op.drop_constraint(op.f("ck_note_icd_suggestions_retrieval_mode_valid"), "note_icd_suggestions", type_="check")
    op.create_check_constraint(
        "retrieval_mode_valid",
        "note_icd_suggestions",
        "retrieval_mode IN ('hybrid', 'trusted_lexical_exact', 'lexical_only', 'legacy_unknown', 'manual')",
    )

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS + NEW_ACTIONS)})"
    )


def downgrade() -> None:
    manual_rows = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM note_icd_suggestions WHERE source = 'clinician_added' OR retrieval_mode = 'manual'")
    )
    if manual_rows:
        raise RuntimeError("Cannot downgrade while manually-added ICD suggestions exist")
    audit_rows = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM audit_logs WHERE action = 'icd.add_manual'")
    )
    if audit_rows:
        raise RuntimeError("Cannot remove icd.add_manual audit action while immutable audit rows use it")

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")

    op.drop_constraint(op.f("ck_note_icd_suggestions_retrieval_mode_valid"), "note_icd_suggestions", type_="check")
    op.create_check_constraint(
        "retrieval_mode_valid",
        "note_icd_suggestions",
        "retrieval_mode IN ('hybrid', 'trusted_lexical_exact', 'lexical_only', 'legacy_unknown')",
    )

    op.drop_constraint(op.f("ck_note_icd_suggestions_source_valid"), "note_icd_suggestions", type_="check")
    op.drop_column("note_icd_suggestions", "source")
