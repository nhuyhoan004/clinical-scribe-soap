"""Add recordings, split audit PHI payload, and tighten status columns.

Revision ID: 20260801_02
Revises: 20260730_01
Create Date: 2026-08-01

Xem docs/architecture/database_guide.md và database_schema.dbml để hiểu lý do
thiết kế. Tóm tắt nội dung:

  - users.hashed_password (NOT NULL) — cần cho BL-004. Nếu migration lỗi trên
    một DB dev đã có dòng users không có hash hợp lệ: TRUNCATE và reseed qua
    ứng dụng, không nhét placeholder giả.
  - patients.gender — server_default 'unknown', backfill được ngay.
  - Bảng recordings — metadata file audio (BL-012/BL-013).
  - transcripts.raw_content / normalizer_version / recording_id.
  - notes.note_type.
  - CHECK constraint cho các cột trạng thái VARCHAR.
  - Composite FK khoá 3 bất biến liên bảng (notes↔encounters,
    notes↔transcripts, transcripts↔recordings).
  - audit_logs tách PHI (before_state/after_state) sang bảng
    audit_log_payloads, thay bằng changed_fields (chỉ tên trường đã đổi).
    Đây là ranh giới ở cấp bảng; để admin thật sự không đọc được payload còn
    cần GRANT/REVOKE theo DB role riêng cho app_admin — nằm ngoài phạm vi
    migration này (phụ thuộc thiết kế BL-004).
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260801_02"
down_revision = "20260730_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # -- users -----------------------------------------------------------
    op.add_column("users", sa.Column("hashed_password", sa.String(255), nullable=False))
    op.create_check_constraint(op.f("ck_users_role_valid"), "users", "role IN ('clinician', 'reviewer', 'admin')")
    op.create_index(op.f("ix_users_role"), "users", ["role"])

    # -- patients ----------------------------------------------------------
    op.add_column("patients", sa.Column("gender", sa.String(20), nullable=False, server_default="unknown"))
    op.create_check_constraint(
        op.f("ck_patients_gender_valid"), "patients", "gender IN ('male', 'female', 'other', 'unknown')"
    )

    # -- encounters ----------------------------------------------------------
    op.create_check_constraint(
        op.f("ck_encounters_status_valid"), "encounters", "status IN ('open', 'closed', 'cancelled')"
    )
    op.create_unique_constraint(op.f("uq_encounters_id_patient_id"), "encounters", ["id", "patient_id"])

    # -- recordings -----------------------------------------------------
    op.create_table(
        "recordings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("encounter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("uploaded_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storage_uri", sa.String(1000), nullable=False),
        sa.Column("original_filename", sa.String(500), nullable=True),
        sa.Column("mime_type", sa.String(100), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("checksum_sha256", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_recordings"),
        sa.UniqueConstraint("id", "encounter_id", name="uq_recordings_id_encounter_id"),
        sa.ForeignKeyConstraint(
            ["encounter_id"], ["encounters.id"], name="fk_recordings_encounter_id_encounters", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_user_id"],
            ["users.id"],
            name="fk_recordings_uploaded_by_user_id_users",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(op.f("ix_recordings_encounter_id"), "recordings", ["encounter_id"])

    # -- transcripts ----------------------------------------------------------
    op.add_column("transcripts", sa.Column("recording_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("transcripts", sa.Column("raw_content", sa.Text(), nullable=True))
    op.add_column(
        "transcripts", sa.Column("normalizer_version", sa.String(20), nullable=False, server_default="v1")
    )
    op.create_index(op.f("ix_transcripts_recording_id"), "transcripts", ["recording_id"])
    op.create_unique_constraint(op.f("uq_transcripts_id_encounter_id"), "transcripts", ["id", "encounter_id"])
    op.create_check_constraint(
        op.f("ck_transcripts_processing_status_valid"),
        "transcripts",
        "processing_status IN ('pending', 'ready', 'failed')",
    )
    op.create_foreign_key(
        op.f("fk_transcripts_recording_id_recordings"),
        "transcripts",
        "recordings",
        ["recording_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_transcripts_recording_encounter_recordings"),
        "transcripts",
        "recordings",
        ["recording_id", "encounter_id"],
        ["id", "encounter_id"],
        ondelete="RESTRICT",
    )

    # -- notes ----------------------------------------------------------
    op.add_column("notes", sa.Column("note_type", sa.String(20), nullable=False, server_default="initial"))
    op.create_check_constraint(
        op.f("ck_notes_note_type_valid"), "notes", "note_type IN ('initial', 'follow_up', 'addendum', 'correction')"
    )
    op.create_foreign_key(
        op.f("fk_notes_encounter_patient_encounters"),
        "notes",
        "encounters",
        ["encounter_id", "patient_id"],
        ["id", "patient_id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_notes_source_transcript_encounter_transcripts"),
        "notes",
        "transcripts",
        ["source_transcript_id", "encounter_id"],
        ["id", "encounter_id"],
        ondelete="RESTRICT",
    )

    # -- note_icd_suggestions ----------------------------------------------------------
    op.create_check_constraint(
        op.f("ck_note_icd_suggestions_status_valid"),
        "note_icd_suggestions",
        "status IN ('suggested', 'accepted', 'rejected')",
    )
    op.create_index(op.f("ix_note_icd_suggestions_icd_code_id"), "note_icd_suggestions", ["icd_code_id"])

    # -- audit_log_payloads -----------------------------------------------
    op.create_table(
        "audit_log_payloads",
        sa.Column("audit_log_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("audit_log_id", name="pk_audit_log_payloads"),
        sa.ForeignKeyConstraint(
            ["audit_log_id"], ["audit_logs.id"], name="fk_audit_log_payloads_audit_log_id_audit_logs", ondelete="CASCADE"
        ),
    )
    op.execute(
        """
        INSERT INTO audit_log_payloads (audit_log_id, before_state, after_state)
        SELECT id, before_state, after_state
        FROM audit_logs
        WHERE before_state IS NOT NULL OR after_state IS NOT NULL
        """
    )
    op.add_column("audit_logs", sa.Column("changed_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.drop_column("audit_logs", "before_state")
    op.drop_column("audit_logs", "after_state")


def downgrade() -> None:
    # -- audit ----------------------------------------------------------
    op.add_column("audit_logs", sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("audit_logs", sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.execute(
        """
        UPDATE audit_logs
        SET before_state = audit_log_payloads.before_state,
            after_state = audit_log_payloads.after_state
        FROM audit_log_payloads
        WHERE audit_logs.id = audit_log_payloads.audit_log_id
        """
    )
    op.drop_column("audit_logs", "changed_fields")
    op.drop_table("audit_log_payloads")

    # -- note_icd_suggestions ----------------------------------------------------------
    op.drop_index(op.f("ix_note_icd_suggestions_icd_code_id"), table_name="note_icd_suggestions")
    op.drop_constraint(op.f("ck_note_icd_suggestions_status_valid"), "note_icd_suggestions", type_="check")

    # -- notes ----------------------------------------------------------
    op.drop_constraint(op.f("fk_notes_source_transcript_encounter_transcripts"), "notes", type_="foreignkey")
    op.drop_constraint(op.f("fk_notes_encounter_patient_encounters"), "notes", type_="foreignkey")
    op.drop_constraint(op.f("ck_notes_note_type_valid"), "notes", type_="check")
    op.drop_column("notes", "note_type")

    # -- transcripts ----------------------------------------------------------
    op.drop_constraint(op.f("fk_transcripts_recording_encounter_recordings"), "transcripts", type_="foreignkey")
    op.drop_constraint(op.f("fk_transcripts_recording_id_recordings"), "transcripts", type_="foreignkey")
    op.drop_constraint(op.f("ck_transcripts_processing_status_valid"), "transcripts", type_="check")
    op.drop_constraint(op.f("uq_transcripts_id_encounter_id"), "transcripts", type_="unique")
    op.drop_index(op.f("ix_transcripts_recording_id"), table_name="transcripts")
    op.drop_column("transcripts", "normalizer_version")
    op.drop_column("transcripts", "raw_content")
    op.drop_column("transcripts", "recording_id")

    # -- recordings ----------------------------------------------------------
    op.drop_index(op.f("ix_recordings_encounter_id"), table_name="recordings")
    op.drop_table("recordings")

    # -- encounters ----------------------------------------------------------
    op.drop_constraint(op.f("uq_encounters_id_patient_id"), "encounters", type_="unique")
    op.drop_constraint(op.f("ck_encounters_status_valid"), "encounters", type_="check")

    # -- patients ----------------------------------------------------------
    op.drop_constraint(op.f("ck_patients_gender_valid"), "patients", type_="check")
    op.drop_column("patients", "gender")

    # -- users ----------------------------------------------------------
    op.drop_index(op.f("ix_users_role"), table_name="users")
    op.drop_constraint(op.f("ck_users_role_valid"), "users", type_="check")
    op.drop_column("users", "hashed_password")
