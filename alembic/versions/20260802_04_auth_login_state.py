"""BL-004: trạng thái khoá đăng nhập trên `users` + bảng phiên `refresh_tokens`.

Revision ID: 20260802_04
Revises: 20260802_03
Create Date: 2026-08-02

Hai thứ được thêm, và vì sao chúng phải nằm ở tầng CSDL:

  - `users.failed_login_count` / `users.locked_until` — AC "sai 5 lần khoá tạm
    5 phút". Đếm trong bộ nhớ tiến trình thì mỗi worker uvicorn có một bộ đếm
    riêng, kẻ dò mật khẩu chỉ cần gửi song song là số lần sai chia đều ra và
    không bao giờ chạm ngưỡng. Đếm trong DB thì mọi worker nhìn chung một số.
    `last_login_at` đi kèm vì màn hình quản trị người dùng cần nó, và vì
    `updated_at` đổi theo mọi thao tác nên không thay thế được.

  - `refresh_tokens` — chốt câu hỏi còn mở của BL-003 ("JWT stateless hay có
    bảng phiên?"). Chọn *lai*: access token stateless (không tra DB, rẻ), còn
    refresh token có bản ghi trong DB. Không có bảng này thì logout chỉ là xoá
    token ở phía trình duyệt — bản sao token nằm trong tay người khác vẫn đổi
    được access token mới cho tới khi hết hạn.

    `token_hash` lưu SHA-256 chứ không lưu chuỗi token: bảng bị đọc trộm thì
    kẻ đọc vẫn không có thứ để gửi lên `/auth/refresh`.

    `replaced_by_token_id` ghi chuỗi xoay vòng. Một refresh token đã bị thay
    thế mà vẫn được dùng lại nghĩa là có hai bên cùng giữ nó — dấu hiệu bị
    đánh cắp — nên tầng ứng dụng thu hồi cả họ token của người dùng đó thay vì
    im lặng cấp token mới.

`ON DELETE CASCADE` trên `user_id` là ngoại lệ có chủ đích giữa một schema toàn
RESTRICT: phiên đăng nhập không phải dữ liệu lâm sàng, xoá tài khoản mà giữ lại
phiên là giữ lại đúng thứ cần biến mất. Bằng chứng ai đã ký note vẫn nằm ở
`notes.signed_by_user_id` (RESTRICT), không mất theo.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260802_04"
down_revision = "20260802_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_users_failed_login_count_non_negative"), "users", "failed_login_count >= 0"
    )

    op.create_table(
        "refresh_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_token_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_refresh_tokens_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_token_id"],
            ["refresh_tokens.id"],
            name=op.f("fk_refresh_tokens_replaced_by_token_id_refresh_tokens"),
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index(op.f("ix_refresh_tokens_user_id"), "refresh_tokens", ["user_id"])
    # Dọn token hết hạn định kỳ sẽ quét theo cột này.
    op.create_index(op.f("ix_refresh_tokens_expires_at"), "refresh_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_refresh_tokens_expires_at"), table_name="refresh_tokens")
    op.drop_index(op.f("ix_refresh_tokens_user_id"), table_name="refresh_tokens")
    op.drop_table("refresh_tokens")

    op.drop_constraint(op.f("ck_users_failed_login_count_non_negative"), "users", type_="check")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "locked_until")
    op.drop_column("users", "failed_login_count")
