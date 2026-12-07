"""Xoá mềm bản nháp note + hành động audit `note.delete`.

Revision ID: 20260813_11
Revises: 20260813_10
Create Date: 2026-08-13

VÌ SAO XOÁ MỀM, KHÔNG XOÁ THẬT:

`audit_logs.note_id` là FK `ON DELETE RESTRICT`, và mỗi note do AI sinh đều có một
dòng audit `agent.run` trỏ vào. Nên `DELETE FROM notes` LUÔN bị chặn — không phải
đôi khi, mà mọi lần. Muốn xoá thật thì phải nới FK đó thành SET NULL, mà `audit_logs`
có trigger chỉ-thêm (revision 05) nên chính UPDATE của SET NULL cũng bị chặn; và cắt
liên kết audit → note là làm mất khả năng truy vết ai đã sinh ra bản nháp nào.

`deleted_at` giữ nguyên hàng rào đó: bản nháp biến mất khỏi giao diện và khỏi lượt
tra "note của ca khám này", còn dấu vết kiểm toán vẫn trỏ vào một dòng có thật.

Chỉ áp cho bản nháp. Note đã KÝ không được xoá kể cả xoá mềm — route từ chối; đó là
cùng luật với C1 (ký xong là khoá).
"""

import sqlalchemy as sa

from alembic import op

revision = "20260813_11"
down_revision = "20260813_10"
branch_labels = None
depends_on = None

# Danh sách của revision 10, cộng `note.delete`. Viết lại đủ ở đây chứ không import
# từ revision cũ: migration phải mô tả trạng thái tại thời điểm của nó.
AUDIT_ACTIONS = (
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
)
PREVIOUS_ACTIONS = tuple(a for a in AUDIT_ACTIONS if a != "note.delete")


def _sql_string_array(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.add_column("notes", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    # Note đã ký thì không được mang dấu xoá — CHECK để luật này nằm ở CSDL, không
    # chỉ nằm trong route.
    op.create_check_constraint(
        "deleted_only_when_not_approved",
        "notes",
        "deleted_at IS NULL OR status <> 'approved'",
    )
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_sql_string_array(AUDIT_ACTIONS)})")


def downgrade() -> None:
    remaining = op.get_bind().scalar(sa.text("SELECT count(*) FROM audit_logs WHERE action = 'note.delete'"))
    if remaining:
        raise RuntimeError(
            f"Còn {remaining} dòng audit `note.delete`. Không lùi được mà không xoá dấu vết "
            "kiểm toán, và audit_logs là bảng chỉ-thêm."
        )
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_sql_string_array(PREVIOUS_ACTIONS)})")
    op.drop_constraint("ck_notes_deleted_only_when_not_approved", "notes", type_="check")
    op.drop_column("notes", "deleted_at")
