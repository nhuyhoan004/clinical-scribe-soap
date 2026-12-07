"""Persist the immutable ICD-10 semantic index in pgvector.

Revision ID: 20260820_15
Revises: 20260815_14
"""

import sqlalchemy as sa
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260820_15"
down_revision = "20260815_14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "icd10_embedding_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("catalog_version", sa.String(64), nullable=False),
        sa.Column("catalog_checksum", sa.String(64), nullable=False),
        sa.Column("embedding_provider", sa.String(32), nullable=False),
        sa.Column("embedding_model", sa.String(255), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), server_default="1024", nullable=False),
        sa.Column("view_builder_version", sa.String(64), nullable=False),
        sa.Column("normalization_version", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), server_default="building", nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("expected_view_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completed_view_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('building', 'failed', 'ready')", name=op.f("ck_icd10_embedding_sets_status_valid")),
        sa.CheckConstraint("NOT active OR status = 'ready'", name=op.f("ck_icd10_embedding_sets_active_requires_ready")),
        sa.CheckConstraint("embedding_dimension = 1024", name=op.f("ck_icd10_embedding_sets_dimension_1024")),
        sa.CheckConstraint("expected_view_count >= 0", name=op.f("ck_icd10_embedding_sets_expected_view_count_nonnegative")),
        sa.CheckConstraint("completed_view_count >= 0", name=op.f("ck_icd10_embedding_sets_completed_view_count_nonnegative")),
        sa.CheckConstraint("attempt_count >= 0", name=op.f("ck_icd10_embedding_sets_attempt_count_nonnegative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_icd10_embedding_sets")),
        sa.UniqueConstraint("fingerprint", name=op.f("uq_icd10_embedding_sets_fingerprint")),
    )
    op.create_index(
        "uq_icd10_active_embedding_set",
        "icd10_embedding_sets",
        [sa.literal_column("(1)")],
        unique=True,
        postgresql_where=sa.text("active = TRUE"),
    )
    op.create_table(
        "icd10_embedding_views",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("icd_code_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("view_key", sa.String(64), nullable=False),
        sa.Column("view_type", sa.String(16), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("view_weight", sa.Float(), server_default="1", nullable=False),
        sa.Column("embedding", VECTOR(1024), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("view_type IN ('canonical', 'alias', 'modifier')", name=op.f("ck_icd10_embedding_views_view_type_valid")),
        sa.CheckConstraint("view_weight > 0 AND view_weight <= 1", name=op.f("ck_icd10_embedding_views_view_weight_valid")),
        sa.ForeignKeyConstraint(["icd_code_id"], ["icd_codes.id"], name=op.f("fk_icd10_embedding_views_icd_code_id_icd_codes"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["set_id"], ["icd10_embedding_sets.id"], name=op.f("fk_icd10_embedding_views_set_id_icd10_embedding_sets"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_icd10_embedding_views")),
        sa.UniqueConstraint("set_id", "view_key", name="uq_icd10_embedding_views_set_view_key"),
    )
    op.create_index("ix_icd10_embedding_views_set_icd", "icd10_embedding_views", ["set_id", "icd_code_id"])

    op.add_column("note_icd_suggestions", sa.Column("retrieval_mode", sa.String(32), server_default="legacy_unknown", nullable=False))
    op.add_column("note_icd_suggestions", sa.Column("reliability", sa.String(32), server_default="review_only", nullable=False))
    op.add_column("note_icd_suggestions", sa.Column("requires_manual_confirmation", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.create_check_constraint("retrieval_mode_valid", "note_icd_suggestions", "retrieval_mode IN ('hybrid', 'trusted_lexical_exact', 'lexical_only', 'legacy_unknown')")
    op.create_check_constraint("reliability_valid", "note_icd_suggestions", "reliability IN ('standard', 'trusted_exact', 'review_only')")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_note_icd_suggestions_reliability_valid"), "note_icd_suggestions", type_="check")
    op.drop_constraint(op.f("ck_note_icd_suggestions_retrieval_mode_valid"), "note_icd_suggestions", type_="check")
    op.drop_column("note_icd_suggestions", "requires_manual_confirmation")
    op.drop_column("note_icd_suggestions", "reliability")
    op.drop_column("note_icd_suggestions", "retrieval_mode")
    op.drop_index("ix_icd10_embedding_views_set_icd", table_name="icd10_embedding_views")
    op.drop_table("icd10_embedding_views")
    op.drop_index("uq_icd10_active_embedding_set", table_name="icd10_embedding_sets")
    op.drop_table("icd10_embedding_sets")
    # Keep the shared extension: another schema/application may also use it.
