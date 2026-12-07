"""BL-012: giữ metadata của tệp transcript bác sĩ tải lên.

Bảng mới `transcript_uploads`. Không sửa, không xoá dữ liệu transcript đang có —
`transcripts` không thêm/bớt cột nào, liên kết đi từ bảng mới trỏ về.

**Vì sao không dùng lại `recordings`?** `database_guide.md` mục 3 định nghĩa
`recordings` là metadata của *file audio* tồn tại trước khi bóc băng, và mục 4 cho
admin quyền đọc metadata của nó. Tên tệp tài liệu có thể chứa tên bệnh nhân, nên
đưa vào đó là âm thầm nới ranh giới PHI của `transcripts` (admin: `—`).

**Vì sao nhảy số 07?** `20260807_07_audit_auth_lifecycle` từng tồn tại ở một commit
đã rời khỏi nhánh, và CSDL của một số máy dev từng bị stamp ở đúng revision đó.
Lấy lại số 07 sẽ khiến alembic ở những máy đó coi như đã chạy và bỏ qua bảng này.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260812_08"
# Nối SAU `20260813_07` của main chứ không song song với nó.
#
# Cả hai nhánh cùng rẽ từ `20260804_06`, nên sau khi merge alembic có HAI head và
# `upgrade head` từ chối chạy ("Multiple head revisions are present"). Bảng
# `transcript_uploads` không đụng gì tới bảng của `20260813_07` nên xếp sau là an
# toàn; đổi phía kia thì phải sửa file của người khác.
#
# Ngày trong TÊN FILE giữ nguyên (đó là ngày viết), chỉ thứ tự áp dụng đổi.
down_revision = "20260813_07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transcript_uploads",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("encounter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("uploaded_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storage_uri", sa.String(length=1000), nullable=False),
        sa.Column("original_filename", sa.String(length=500), nullable=False),
        sa.Column("file_kind", sa.String(length=10), nullable=False),
        sa.Column("declared_mime_type", sa.String(length=200), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_uploads")),
        sa.UniqueConstraint("transcript_id", name=op.f("uq_transcript_uploads_transcript_id")),
        sa.CheckConstraint("file_kind IN ('txt', 'md', 'docx')", name=op.f("ck_transcript_uploads_file_kind_valid")),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_transcript_uploads_size_bytes_positive")),
        # RESTRICT khắp nơi, giống `recordings`: tệp gốc là bằng chứng đối chiếu,
        # không được biến mất theo một lượt xoá ở bảng khác.
        sa.ForeignKeyConstraint(
            ["encounter_id"],
            ["encounters.id"],
            name=op.f("fk_transcript_uploads_encounter_id_encounters"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_user_id"],
            ["users.id"],
            name=op.f("fk_transcript_uploads_uploaded_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        # FK ghép ép tệp và transcript cùng một ca khám. Dựa vào
        # `uq_transcripts_id_encounter_id` có từ 20260730_01.
        sa.ForeignKeyConstraint(
            ["transcript_id", "encounter_id"],
            ["transcripts.id", "transcripts.encounter_id"],
            name=op.f("fk_transcript_uploads_transcript_encounter_transcripts"),
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        op.f("ix_transcript_uploads_encounter_id"),
        "transcript_uploads",
        ["encounter_id"],
        unique=False,
    )


def downgrade() -> None:
    # Chỉ tháo đúng thứ revision này dựng lên. Tệp trên đĩa KHÔNG bị xoá ở đây:
    # xoá PHI khỏi ổ đĩa là việc của BL-046, và một lệnh downgrade lỡ tay không
    # được phép thành lệnh huỷ bằng chứng.
    op.drop_index(op.f("ix_transcript_uploads_encounter_id"), table_name="transcript_uploads")
    op.drop_table("transcript_uploads")
