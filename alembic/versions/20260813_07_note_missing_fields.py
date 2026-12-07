"""BL-053: checklist trường còn thiếu của từng note.

Revision ID: 20260813_07
Revises: 20260804_06
Create Date: 2026-08-13

Vì sao cần bảng mới thay vì nhét vào chỗ có sẵn:

  - `note_versions.content_snapshot` (JSONB) giữ được *danh sách* trường thiếu
    mà BL-024 sinh ra, và BL-016 đã cất bản có cấu trúc vào đó. Nhưng bảng ấy
    là lịch sử chỉ-thêm: một dòng đã ghi không được sửa. Trạng thái "bác sĩ đã
    kiểm mục này" thì đổi theo thời gian, nên không thuộc về đó.

  - Nhét cờ đã-kiểm vào `notes` cũng không được: số mục thiếu thay đổi theo
    từng note, không phải một tập cột cố định.

`acknowledged_at` và `acknowledged_by_user_id` đi thành cặp, khoá bằng CHECK hai
chiều giống `ck_notes_signoff_complete`: viết thành hai mệnh đề `=` riêng chứ
không gộp AND, vì gộp thì trường hợp "chưa kiểm mà đã có tên người kiểm" lọt
qua do cả hai vế cùng false.

`ON DELETE CASCADE` trên `note_id`: checklist không có nghĩa gì khi rời khỏi
note của nó, giống `note_versions`. Còn `acknowledged_by_user_id` là RESTRICT —
đó là dấu vết một người đã làm gì, cùng luật với phần còn lại của schema.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260813_07"
down_revision = "20260804_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "note_missing_fields",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("note_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False, server_default="warning"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("question_hint", sa.Text(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_note_missing_fields")),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            name=op.f("fk_note_missing_fields_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by_user_id"],
            ["users.id"],
            name=op.f("fk_note_missing_fields_acknowledged_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("note_id", "field", name="uq_note_missing_fields_note_field"),
        sa.CheckConstraint("severity IN ('blocking', 'warning')", name="severity_valid"),
        sa.CheckConstraint(
            "(acknowledged_at IS NULL) = (acknowledged_by_user_id IS NULL)",
            name="acknowledgement_complete",
        ),
    )
    op.create_index(op.f("ix_note_missing_fields_note_id"), "note_missing_fields", ["note_id"])
    # RESTRICT trên người xác nhận -> mỗi lần xoá user Postgres phải quét bảng này.
    op.create_index(
        op.f("ix_note_missing_fields_acknowledged_by_user_id"),
        "note_missing_fields",
        ["acknowledged_by_user_id"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_note_missing_fields_acknowledged_by_user_id"), table_name="note_missing_fields")
    op.drop_index(op.f("ix_note_missing_fields_note_id"), table_name="note_missing_fields")
    op.drop_table("note_missing_fields")
