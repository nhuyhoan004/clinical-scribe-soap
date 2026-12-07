"""Bỏ vai reviewer: bác sĩ phụ trách ca khám tự ký note của mình.

Revision ID: 20260802_03
Revises: 20260801_02
Create Date: 2026-08-02

Quyết định của team: hệ thống chỉ còn 2 role (`clinician`, `admin`). Không có
người duyệt thứ hai — bác sĩ khám ca nào thì tự rà soát và ký note của ca đó.
HITL không đổi: AI vẫn chỉ sinh ra bản nháp, chỉ con người mới ký được.

Hệ quả, và vì sao mỗi thay đổi dưới đây là cần thiết:

  - Quy trình 2 người trước đây chính là thứ đảm bảo "note approved thì đã có
    người duyệt". Bỏ vai đó đi thì không còn gì đảm bảo, nên phải chuyển ràng
    buộc xuống tầng CSDL (ck_notes_signoff_complete) — và ràng buộc đó phải
    khoá CẢ HAI CHIỀU: approved-mà-thiếu-chữ-ký, VÀ chưa-approved-mà-lại-có-
    sẵn-chữ-ký. Viết `(status = 'approved') = (A AND B)` chỉ khoá được chiều
    đầu, vì khi status khác approved mà A hoặc B còn sót giá trị cũ, hai vế
    vẫn có thể cùng false. Phải tách 2 mệnh đề `=` độc lập.
  - `pending_review` mất nghĩa (không còn ai để chờ) -> xoá khỏi enum. Postgres
    không có `ALTER TYPE ... DROP VALUE`, phải đổi cả type; rẻ lúc bảng còn
    rỗng, đắt về sau, nên làm ngay bây giờ.
  - `signed_at` — màn hình "Note đã ký" (docs/design/ui-flow-wireframe.md) cần
    hiển thị thời điểm ký. Không mượn `updated_at` được vì cột đó đổi mỗi lần
    sửa note.
  - `reviewer_id` đổi tên thành `signed_by_user_id`: cột này giờ nghĩa là
    "người đã ký", không phải "người duyệt thứ hai" — tên cũ là di sản của
    thiết kế 3 role. Đổi ngay bây giờ (bảng còn rỗng) rẻ hơn nhiều so với đổi
    sau khi đã có dữ liệu và code phụ thuộc vào tên cột.
  - `signed_by_user_id` đổi từ ON DELETE SET NULL sang RESTRICT: đây là cột
    duy nhất ghi ai đã ký, xoá tài khoản không được phép làm chữ ký bốc hơi
    trong khi note vẫn mang trạng thái approved. Khoá tài khoản bằng
    `is_active`. Đi kèm: thêm index cho cột này, vì RESTRICT nghĩa là mỗi lần
    xoá user, Postgres phải quét bảng notes tìm dòng tham chiếu.
  - Composite FK (encounter_id, signed_by_user_id) -> encounters(id,
    clinician_id): "bệnh án của ai người đó ký". Sau khi bỏ vai reviewer thì
    đây là luật phân quyền duy nhất còn lại của luồng lâm sàng, nên không để
    nó chỉ nằm ở tầng ứng dụng.

Các câu UPDATE dọn dữ liệu bên dưới là để migration chạy được trên DB dev đã
có dữ liệu cũ. Nguyên tắc: dữ liệu không chứng minh được là đã ký hợp lệ thì
trả về `draft`, không bịa ra người ký hay thời điểm ký; và note không phải
`approved` thì không được giữ lại chữ ký cũ (mới khoá được CHECK 2 chiều).

Cả hai lần xoá `reviewer_id` bên dưới đều là XOÁ VĨNH VIỄN — trên một DB đã có
dữ liệu duyệt note thật, đây là mất dấu vết không phục hồi được ("ai từng
duyệt note X trước đây" biến mất, không truy lại được). Vì vậy mỗi lần xoá đều
ghi một dòng vào `audit_logs` trước, đúng mục đích bảng đó sinh ra ("ai, làm
gì, lúc nào, đổi mục gì" — xem docs/architecture/database_guide.md mục 5).
`actor_user_id` để NULL vì đây là hành động của migration, không phải người
dùng cụ thể. Các dòng audit này KHÔNG bị xoá ở downgrade() — audit_logs là
append-only (không UPDATE/DELETE), xoá lịch sử khi downgrade sẽ tự mâu thuẫn
với chính mục đích của bảng.
"""

from alembic import op
import sqlalchemy as sa


revision = "20260802_03"
down_revision = "20260801_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # -- users: 3 role -> 2 -------------------------------------------------
    op.execute("UPDATE users SET role = 'clinician' WHERE role = 'reviewer'")
    op.drop_constraint(op.f("ck_users_role_valid"), "users", type_="check")
    op.create_check_constraint(op.f("ck_users_role_valid"), "users", "role IN ('clinician', 'admin')")

    # -- dọn dữ liệu trước khi siết ràng buộc -------------------------------
    # Người ký không phải bác sĩ của ca khám -> chữ ký không hợp lệ theo luật mới.
    # Ghi audit TRƯỚC khi xoá, không thì mất dấu "ai từng được ghi là đã ký".
    op.execute(
        """
        INSERT INTO audit_logs (id, actor_user_id, action, resource_type, resource_id,
                                 changed_fields, request_metadata, created_at)
        SELECT
            gen_random_uuid(), NULL, 'migration_20260802_03_signer_not_encounter_clinician',
            'note', notes.id, '["reviewer_id"]'::jsonb,
            jsonb_build_object(
                'previous_reviewer_id', notes.reviewer_id::text,
                'previous_status', notes.status::text
            ),
            now()
        FROM notes
        WHERE notes.reviewer_id IS NOT NULL
          AND notes.reviewer_id IS DISTINCT FROM (
              SELECT encounters.clinician_id FROM encounters WHERE encounters.id = notes.encounter_id
          )
        """
    )
    op.execute(
        """
        UPDATE notes SET reviewer_id = NULL
        WHERE reviewer_id IS NOT NULL
          AND reviewer_id IS DISTINCT FROM (
              SELECT encounters.clinician_id FROM encounters WHERE encounters.id = notes.encounter_id
          )
        """
    )
    op.execute("UPDATE notes SET status = 'draft' WHERE status = 'pending_review'")

    # -- note_status: xoá 'pending_review' ----------------------------------
    # Postgres không có ALTER TYPE ... DROP VALUE -> phải thay nguyên type.
    op.execute("ALTER TYPE note_status RENAME TO note_status_old")
    op.execute("CREATE TYPE note_status AS ENUM ('draft', 'approved')")
    op.execute("ALTER TABLE notes ALTER COLUMN status DROP DEFAULT")
    op.execute("ALTER TABLE notes ALTER COLUMN status TYPE note_status USING status::text::note_status")
    op.execute("ALTER TABLE notes ALTER COLUMN status SET DEFAULT 'draft'")
    op.execute("DROP TYPE note_status_old")

    # -- notes.signed_at + bằng chứng ký duyệt ------------------------------
    op.add_column("notes", sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE notes SET signed_at = updated_at WHERE status = 'approved' AND reviewer_id IS NOT NULL"
    )
    op.execute("UPDATE notes SET status = 'draft', signed_at = NULL WHERE status = 'approved' AND reviewer_id IS NULL")
    # Chiều còn lại của CHECK 2 chiều: note không approved thì không được giữ
    # chữ ký sót lại (vd. note vừa bị hạ từ approved xuống draft ở dev data cũ).
    # Cũng ghi audit trước khi xoá, cùng lý do với lần xoá ở trên.
    op.execute(
        """
        INSERT INTO audit_logs (id, actor_user_id, action, resource_type, resource_id,
                                 changed_fields, request_metadata, created_at)
        SELECT
            gen_random_uuid(), NULL, 'migration_20260802_03_note_not_approved_signature_cleared',
            'note', notes.id, '["reviewer_id"]'::jsonb,
            jsonb_build_object(
                'previous_reviewer_id', notes.reviewer_id::text,
                'status_at_migration', notes.status::text
            ),
            now()
        FROM notes
        WHERE notes.reviewer_id IS NOT NULL AND notes.status <> 'approved'
        """
    )
    op.execute("UPDATE notes SET reviewer_id = NULL WHERE status <> 'approved'")

    # -- reviewer_id -> signed_by_user_id ------------------------------------
    op.alter_column("notes", "reviewer_id", new_column_name="signed_by_user_id")

    op.create_check_constraint(
        op.f("ck_notes_signoff_complete"),
        "notes",
        "(status = 'approved') = (signed_by_user_id IS NOT NULL)"
        " AND (status = 'approved') = (signed_at IS NOT NULL)",
    )

    # -- signed_by_user_id: SET NULL -> RESTRICT, thêm index -----------------
    op.drop_constraint(op.f("fk_notes_reviewer_id_users"), "notes", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_notes_signed_by_user_id_users"),
        "notes",
        "users",
        ["signed_by_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_notes_signed_by_user_id"), "notes", ["signed_by_user_id"])

    # -- "bệnh án của ai người đó ký" ---------------------------------------
    op.create_unique_constraint(op.f("uq_encounters_id_clinician_id"), "encounters", ["id", "clinician_id"])
    op.create_foreign_key(
        op.f("fk_notes_encounter_signer_encounters"),
        "notes",
        "encounters",
        ["encounter_id", "signed_by_user_id"],
        ["id", "clinician_id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    # -- "bệnh án của ai người đó ký" ---------------------------------------
    op.drop_constraint(op.f("fk_notes_encounter_signer_encounters"), "notes", type_="foreignkey")
    op.drop_constraint(op.f("uq_encounters_id_clinician_id"), "encounters", type_="unique")

    # -- signed_by_user_id: RESTRICT -> SET NULL, bỏ index --------------------
    op.drop_index(op.f("ix_notes_signed_by_user_id"), table_name="notes")
    op.drop_constraint(op.f("fk_notes_signed_by_user_id_users"), "notes", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_notes_reviewer_id_users"), "notes", "users", ["signed_by_user_id"], ["id"], ondelete="SET NULL"
    )

    op.drop_constraint(op.f("ck_notes_signoff_complete"), "notes", type_="check")

    # -- signed_by_user_id -> reviewer_id ------------------------------------
    op.alter_column("notes", "signed_by_user_id", new_column_name="reviewer_id")

    # -- notes.signed_at ------------------------------------------------------
    op.drop_column("notes", "signed_at")

    # -- note_status: trả lại 'pending_review' ------------------------------
    op.execute("ALTER TYPE note_status RENAME TO note_status_old")
    op.execute("CREATE TYPE note_status AS ENUM ('draft', 'pending_review', 'approved')")
    op.execute("ALTER TABLE notes ALTER COLUMN status DROP DEFAULT")
    op.execute("ALTER TABLE notes ALTER COLUMN status TYPE note_status USING status::text::note_status")
    op.execute("ALTER TABLE notes ALTER COLUMN status SET DEFAULT 'draft'")
    op.execute("DROP TYPE note_status_old")

    # -- users: 2 role -> 3 -------------------------------------------------
    op.drop_constraint(op.f("ck_users_role_valid"), "users", type_="check")
    op.create_check_constraint(
        op.f("ck_users_role_valid"), "users", "role IN ('clinician', 'reviewer', 'admin')"
    )
