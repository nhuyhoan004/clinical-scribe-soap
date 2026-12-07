"""Add durable unified STT jobs and word-level audio provenance.

Revision ID: 20260828_19
Revises: 20260826_18
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260828_19"
down_revision = "20260826_18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_transcript_speaker_assignments_assignment_source_valid"),
        "transcript_speaker_assignments",
        type_="check",
    )
    op.create_check_constraint(
        "assignment_source_valid",
        "transcript_speaker_assignments",
        "assignment_source IN ('llm', 'fallback', 'clinician')",
    )
    op.add_column("recordings", sa.Column("canonical_storage_uri", sa.String(1000), nullable=True))
    op.add_column("recordings", sa.Column("canonical_checksum_sha256", sa.String(64), nullable=True))
    op.add_column("recordings", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.execute(
        sa.text("UPDATE recordings SET duration_ms = duration_seconds * 1000 WHERE duration_seconds IS NOT NULL")
    )

    op.create_table(
        "stt_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recording_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(32), server_default="queued", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("pipeline_version", sa.String(32), server_default="stt_v2", nullable=False),
        sa.Column("config_snapshot", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'failed')", name=op.f("ck_stt_jobs_status_valid")
        ),
        sa.CheckConstraint("attempt_count >= 0 AND attempt_count <= 1", name=op.f("ck_stt_jobs_attempt_count_valid")),
        sa.CheckConstraint(
            "(status = 'succeeded') = (transcript_id IS NOT NULL)",
            name=op.f("ck_stt_jobs_success_has_transcript"),
        ),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["recordings.id"], name=op.f("fk_stt_jobs_recording_id_recordings"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["transcripts.id"],
            name=op.f("fk_stt_jobs_transcript_id_transcripts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stt_jobs")),
        sa.UniqueConstraint("recording_id", name="uq_stt_jobs_recording_id"),
    )
    op.create_index("ix_stt_jobs_status_created_at", "stt_jobs", ["status", "created_at"])

    op.create_table(
        "transcript_words",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("word_id", sa.String(100), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("speaker_cluster_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("attribution_status", sa.String(32), nullable=False),
        sa.Column("source_chunk_id", sa.String(100), nullable=False),
        sa.Column("provider_word_id", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name=op.f("ck_transcript_words_ordinal_nonnegative")),
        sa.CheckConstraint("start_ms >= 0 AND end_ms > start_ms", name=op.f("ck_transcript_words_time_range_valid")),
        sa.CheckConstraint(
            "attribution_status IN ('attributed', 'ambiguous', 'overlap', 'unknown')",
            name=op.f("ck_transcript_words_attribution_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["transcripts.id"],
            name=op.f("fk_transcript_words_transcript_id_transcripts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_words")),
        sa.UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_words_transcript_ordinal"),
        sa.UniqueConstraint("transcript_id", "word_id", name="uq_transcript_words_transcript_word"),
    )
    op.create_index("ix_transcript_words_transcript_id", "transcript_words", ["transcript_id"])

    op.create_table(
        "transcript_speaker_spans",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("span_id", sa.String(100), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("speaker_cluster_id", sa.String(64), nullable=False),
        sa.Column("is_overlap", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name=op.f("ck_transcript_speaker_spans_ordinal_nonnegative")),
        sa.CheckConstraint(
            "start_ms >= 0 AND end_ms > start_ms", name=op.f("ck_transcript_speaker_spans_time_range_valid")
        ),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["transcripts.id"],
            name=op.f("fk_transcript_speaker_spans_transcript_id_transcripts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_speaker_spans")),
        sa.UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_speaker_spans_transcript_ordinal"),
    )
    op.create_index("ix_transcript_speaker_spans_transcript_id", "transcript_speaker_spans", ["transcript_id"])

    op.create_table(
        "transcript_utterances",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("utterance_id", sa.String(100), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("speaker_cluster_id", sa.String(64), nullable=True),
        sa.Column("role", sa.String(32), server_default="unknown", nullable=False),
        sa.Column("attribution_status", sa.String(32), nullable=False),
        sa.Column("first_word_ordinal", sa.Integer(), nullable=False),
        sa.Column("last_word_ordinal", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name=op.f("ck_transcript_utterances_ordinal_nonnegative")),
        sa.CheckConstraint(
            "start_ms >= 0 AND end_ms > start_ms", name=op.f("ck_transcript_utterances_time_range_valid")
        ),
        sa.CheckConstraint(
            "first_word_ordinal >= 0 AND last_word_ordinal >= first_word_ordinal",
            name=op.f("ck_transcript_utterances_word_range_valid"),
        ),
        sa.CheckConstraint(
            "role IN ('doctor', 'patient', 'caregiver', 'clinician_other', 'other', 'unknown')",
            name=op.f("ck_transcript_utterances_role_valid"),
        ),
        sa.CheckConstraint(
            "attribution_status IN ('attributed', 'ambiguous', 'overlap', 'unknown')",
            name=op.f("ck_transcript_utterances_attribution_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["transcripts.id"],
            name=op.f("fk_transcript_utterances_transcript_id_transcripts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_utterances")),
        sa.UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_utterances_transcript_ordinal"),
        sa.UniqueConstraint("transcript_id", "utterance_id", name="uq_transcript_utterances_transcript_utterance"),
    )
    op.create_index("ix_transcript_utterances_transcript_id", "transcript_utterances", ["transcript_id"])


def downgrade() -> None:
    op.drop_index("ix_transcript_utterances_transcript_id", table_name="transcript_utterances")
    op.drop_table("transcript_utterances")
    op.drop_index("ix_transcript_speaker_spans_transcript_id", table_name="transcript_speaker_spans")
    op.drop_table("transcript_speaker_spans")
    op.drop_index("ix_transcript_words_transcript_id", table_name="transcript_words")
    op.drop_table("transcript_words")
    op.drop_index("ix_stt_jobs_status_created_at", table_name="stt_jobs")
    op.drop_table("stt_jobs")
    op.drop_column("recordings", "canonical_checksum_sha256")
    op.drop_column("recordings", "canonical_storage_uri")
    op.drop_column("recordings", "duration_ms")
    op.execute(
        sa.text(
            "UPDATE transcript_speaker_assignments SET assignment_source = 'llm' WHERE assignment_source = 'fallback'"
        )
    )
    op.drop_constraint(
        op.f("ck_transcript_speaker_assignments_assignment_source_valid"),
        "transcript_speaker_assignments",
        type_="check",
    )
    op.create_check_constraint(
        "assignment_source_valid",
        "transcript_speaker_assignments",
        "assignment_source IN ('llm', 'clinician')",
    )
