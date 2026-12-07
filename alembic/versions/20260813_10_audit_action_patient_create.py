"""Thêm `patient.create` vào danh sách hành động được ghi audit.

Revision ID: 20260813_10
Revises: 20260813_09
Create Date: 2026-08-13

`POST /patients` ghi một bản ghi mang PHI (`legal_name`), nên phải để lại dấu vết
— nhưng `ck_audit_logs_action_valid` (dựng ở revision `20260804_06`) chỉ nhận đúng
12 tên hành động, và chèn tên thứ 13 là bị CHECK từ chối.

Đây cũng chính là lý do revision 06 bỏ native enum và dùng CHECK: enum không xoá
được giá trị đã thêm, còn từ vựng audit thì dài ra theo từng luồng mới. Chỗ này là
lần dài ra đầu tiên — sửa CHECK là thay cả danh sách, không "thêm một giá trị".

Không đụng tới dữ liệu: chỉ thay điều kiện của constraint.
"""

import sqlalchemy as sa  # noqa: F401  — alembic tự sinh import này; giữ cho khớp các revision khác

from alembic import op

revision = "20260813_10"
down_revision = "20260813_09"
branch_labels = None
depends_on = None

# Nguyên văn danh sách của revision 06, cộng `patient.create`. Viết lại đủ ở đây
# chứ không import từ revision cũ: migration phải mô tả trạng thái tại thời điểm
# của nó, và sửa hằng số ở file cũ sẽ làm hai lần chạy khác nhau ra hai kết quả.
AUDIT_ACTIONS = (
    "patient.create",
    "encounter.create",
    "agent.run",
    "note.edit",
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

PREVIOUS_ACTIONS = tuple(action for action in AUDIT_ACTIONS if action != "patient.create")


def _sql_string_array(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid",
        "audit_logs",
        f"action IN ({_sql_string_array(AUDIT_ACTIONS)})",
    )


def downgrade() -> None:
    # Còn dòng `patient.create` nào thì constraint cũ không dựng lại được. Xoá
    # dòng audit để lùi migration là điều KHÔNG được làm — `audit_logs` là bảng
    # chỉ-thêm (revision 05). Nên báo lỗi rõ ràng thay vì âm thầm xoá.
    remaining = op.get_bind().scalar(sa.text("SELECT count(*) FROM audit_logs WHERE action = 'patient.create'"))
    if remaining:
        raise RuntimeError(
            f"Còn {remaining} dòng audit `patient.create`. Không lùi được revision này mà không xoá "
            "dấu vết kiểm toán, và audit_logs là bảng chỉ-thêm."
        )
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint(
        "action_valid",
        "audit_logs",
        f"action IN ({_sql_string_array(PREVIOUS_ACTIONS)})",
    )
