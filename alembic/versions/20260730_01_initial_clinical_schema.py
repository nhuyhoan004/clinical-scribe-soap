"""Create the initial clinical-note schema.

Revision ID: 20260730_01
Revises:
Create Date: 2026-07-30

Viết lại 2026-08-01: thay `Base.metadata.create_all()` bằng op.create_table()
tường minh. Lý do: create_all() không phải bản chụp cố định — chạy lại từ đầu
sẽ tạo schema theo models HIỆN TẠI, không phải schema tại thời điểm viết
migration này. Hệ quả: không thể thêm migration _02 dạng delta (fresh install
sẽ lỗi vì constraint đã được create_all tạo sẵn từ trước).

Nội dung bảng KHÔNG đổi so với bản gốc — đây thuần là đổi cách khai báo, để
mở đường cho migration _02 (xem docs/architecture/database_schema.dbml, phần
[BỔ SUNG]).

Tên constraint đặt tay theo NAMING_CONVENTION trong src/db/base.py, để
`alembic revision --autogenerate` sau này so khớp với models mà không sinh ra
diff giả.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260730_01"
down_revision = None
branch_labels = None
depends_on = None


note_status = postgresql.ENUM("draft", "pending_review", "approved", name="note_status")


def upgrade() -> None:
    bind = op.get_bind()
    note_status.create(bind, checkfirst=True)

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("role", sa.String(50), nullable=False, server_default="clinician"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    op.create_table(
        "patients",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("patient_identifier", sa.String(100), nullable=False),
        sa.Column("legal_name", sa.String(300), nullable=False),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_patients"),
        sa.UniqueConstraint("patient_identifier", name="uq_patients_patient_identifier"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name="fk_patients_created_by_user_id_users", ondelete="RESTRICT"
        ),
    )
    op.create_index(
        "ix_patients_created_by_created_at", "patients", ["created_by_user_id", "created_at"]
    )

    op.create_table(
        "encounters",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("patient_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("clinician_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("encounter_type", sa.String(100), nullable=False),
        sa.Column("status", sa.String(50), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_encounters"),
        sa.ForeignKeyConstraint(
            ["patient_id"], ["patients.id"], name="fk_encounters_patient_id_patients", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["clinician_id"], ["users.id"], name="fk_encounters_clinician_id_users", ondelete="RESTRICT"
        ),
    )
    op.create_index("ix_encounters_patient_occurred_at", "encounters", ["patient_id", "occurred_at"])
    op.create_index("ix_encounters_clinician_id", "encounters", ["clinician_id"])

    op.create_table(
        "transcripts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("encounter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source", sa.String(100), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("language", sa.String(20), nullable=False, server_default="en"),
        sa.Column("processing_status", sa.String(50), nullable=False, server_default="ready"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_transcripts"),
        sa.ForeignKeyConstraint(
            ["encounter_id"], ["encounters.id"], name="fk_transcripts_encounter_id_encounters", ondelete="RESTRICT"
        ),
    )
    op.create_index("ix_transcripts_encounter_id", "transcripts", ["encounter_id"])

    op.create_table(
        "notes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("patient_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("encounter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_transcript_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("author_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reviewer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "status",
            postgresql.ENUM("draft", "pending_review", "approved", name="note_status", create_type=False),
            nullable=False,
            server_default="draft",
        ),
        sa.Column("subjective", sa.Text(), nullable=True),
        sa.Column("objective", sa.Text(), nullable=True),
        sa.Column("assessment", sa.Text(), nullable=True),
        sa.Column("plan", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_notes"),
        sa.ForeignKeyConstraint(
            ["patient_id"], ["patients.id"], name="fk_notes_patient_id_patients", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["encounter_id"], ["encounters.id"], name="fk_notes_encounter_id_encounters", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_transcript_id"],
            ["transcripts.id"],
            name="fk_notes_source_transcript_id_transcripts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name="fk_notes_author_id_users", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], name="fk_notes_reviewer_id_users", ondelete="SET NULL"),
    )
    op.create_index("ix_notes_patient_created_at", "notes", ["patient_id", "created_at"])
    op.create_index("ix_notes_encounter_created_at", "notes", ["encounter_id", "created_at"])
    op.create_index("ix_notes_author_status", "notes", ["author_id", "status"])

    op.create_table(
        "note_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("note_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("change_reason", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_note_versions"),
        sa.UniqueConstraint("note_id", "version_number", name="uq_note_versions_note_version"),
        sa.ForeignKeyConstraint(["note_id"], ["notes.id"], name="fk_note_versions_note_id_notes", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_note_versions_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
    )

    op.create_table(
        "icd_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("coding_system", sa.String(30), nullable=False, server_default="ICD-10"),
        sa.Column("code_version", sa.String(30), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_icd_codes"),
        sa.UniqueConstraint("code", name="uq_icd_codes_code"),
    )
    op.create_index("ix_icd_codes_code", "icd_codes", ["code"])

    op.create_table(
        "note_icd_suggestions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("note_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("icd_code_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("status", sa.String(50), nullable=False, server_default="suggested"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_note_icd_suggestions"),
        sa.UniqueConstraint("note_id", "icd_code_id", name="uq_note_icd_suggestions_note_icd"),
        sa.ForeignKeyConstraint(
            ["note_id"], ["notes.id"], name="fk_note_icd_suggestions_note_id_notes", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["icd_code_id"],
            ["icd_codes.id"],
            name="fk_note_icd_suggestions_icd_code_id_icd_codes",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_note_icd_suggestions_note_id", "note_icd_suggestions", ["note_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("resource_type", sa.String(100), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("request_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_audit_logs"),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name="fk_audit_logs_actor_user_id_users", ondelete="SET NULL"
        ),
    )
    op.create_index("ix_audit_logs_resource_created_at", "audit_logs", ["resource_type", "resource_id", "created_at"])
    op.create_index("ix_audit_logs_actor_created_at", "audit_logs", ["actor_user_id", "created_at"])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("note_icd_suggestions")
    op.drop_table("icd_codes")
    op.drop_table("note_versions")
    op.drop_table("notes")
    op.drop_table("transcripts")
    op.drop_table("encounters")
    op.drop_table("patients")
    op.drop_table("users")

    bind = op.get_bind()
    note_status.drop(bind, checkfirst=True)
