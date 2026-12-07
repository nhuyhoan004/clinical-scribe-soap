"""Persist diarized STT segments and clinician-correctable speaker mappings.

Revision ID: 20260824_17
Revises: 20260822_16
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260824_17"
down_revision = "20260822_16"
branch_labels = None
depends_on = None

PREVIOUS_ACTIONS = (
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
    "agent.guardrail.out_of_scope",
    "agent.guardrail.diagnosis_treatment",
    "agent.guardrail.prompt_injection",
    "agent.guardrail.failure",
    "user.create",
    "user.activate",
    "user.deactivate",
    "user.delete",
    "encounter.delete",
    "patient.edit",
    "icd.add_manual",
)
NEW_ACTIONS = ("transcript.speaker_mapping",)


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.add_column("recordings", sa.Column("transcription_model", sa.String(255), nullable=True))
    op.add_column(
        "transcripts",
        sa.Column("speaker_mapping_status", sa.String(32), server_default="not_applicable", nullable=False),
    )
    op.create_check_constraint(
        "speaker_mapping_status_valid",
        "transcripts",
        "speaker_mapping_status IN ('not_applicable', 'suggested', 'needs_review', 'confirmed')",
    )
    # Legacy recording transcripts have no provider segments and their old
    # speaker labels may have come from the removed heuristic. Never silently
    # present that output as a confirmed mapping after this migration.
    op.execute(sa.text("UPDATE transcripts SET speaker_mapping_status = 'needs_review' WHERE source = 'recording'"))

    op.create_table(
        "transcript_segments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_segment_id", sa.String(100), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("start_seconds", sa.Float(), nullable=False),
        sa.Column("end_seconds", sa.Float(), nullable=False),
        sa.Column("speaker_id", sa.String(64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name=op.f("ck_transcript_segments_ordinal_nonnegative")),
        sa.CheckConstraint("start_seconds >= 0", name=op.f("ck_transcript_segments_start_nonnegative")),
        sa.CheckConstraint("end_seconds > start_seconds", name=op.f("ck_transcript_segments_time_range_valid")),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["transcripts.id"],
            name=op.f("fk_transcript_segments_transcript_id_transcripts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_segments")),
        sa.UniqueConstraint("transcript_id", "provider_segment_id", name="uq_transcript_segments_transcript_segment"),
        sa.UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_segments_transcript_ordinal"),
    )
    op.create_index("ix_transcript_segments_transcript_id", "transcript_segments", ["transcript_id"])

    op.create_table(
        "transcript_speaker_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transcript_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("speaker_id", sa.String(64), nullable=False),
        sa.Column("suggested_role", sa.String(32), nullable=False),
        sa.Column("confirmed_role", sa.String(32), nullable=True),
        sa.Column("assignment_source", sa.String(32), server_default="llm", nullable=False),
        sa.Column("evidence_segment_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("requires_review", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("classifier_model", sa.String(255), nullable=False),
        sa.Column("classifier_prompt_version", sa.String(32), nullable=False),
        sa.Column("review_status", sa.String(32), server_default="needs_review", nullable=False),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "suggested_role IN ('doctor', 'patient', 'caregiver', 'clinician_other', 'other', 'unknown')",
            name=op.f("ck_transcript_speaker_assignments_suggested_role_valid"),
        ),
        sa.CheckConstraint(
            "confirmed_role IS NULL OR confirmed_role IN ('doctor', 'patient')",
            name=op.f("ck_transcript_speaker_assignments_confirmed_role_valid"),
        ),
        sa.CheckConstraint(
            "assignment_source IN ('llm', 'clinician')",
            name=op.f("ck_transcript_speaker_assignments_assignment_source_valid"),
        ),
        sa.CheckConstraint(
            "review_status IN ('suggested', 'needs_review', 'confirmed')",
            name=op.f("ck_transcript_speaker_assignments_review_status_valid"),
        ),
        sa.CheckConstraint(
            "(review_status = 'confirmed') = (confirmed_role IS NOT NULL)",
            name=op.f("ck_transcript_speaker_assignments_confirmation_complete"),
        ),
        sa.CheckConstraint(
            "(reviewed_at IS NULL) = (reviewed_by_user_id IS NULL)",
            name=op.f("ck_transcript_speaker_assignments_reviewer_complete"),
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_user_id"],
            ["users.id"],
            name=op.f("fk_transcript_speaker_assignments_reviewed_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transcript_id"],
            ["transcripts.id"],
            name=op.f("fk_transcript_speaker_assignments_transcript_id_transcripts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_speaker_assignments")),
        sa.UniqueConstraint("transcript_id", "speaker_id", name="uq_transcript_speaker_assignments_transcript_speaker"),
    )
    op.create_index(
        "ix_transcript_speaker_assignments_transcript_id",
        "transcript_speaker_assignments",
        ["transcript_id"],
    )

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS + NEW_ACTIONS)})")


def downgrade() -> None:
    audit_rows = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM audit_logs WHERE action = 'transcript.speaker_mapping'")
    )
    if audit_rows:
        raise RuntimeError("Cannot remove transcript speaker mapping while immutable audit rows use it")

    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")
    op.create_check_constraint("action_valid", "audit_logs", f"action IN ({_values(PREVIOUS_ACTIONS)})")

    op.drop_index("ix_transcript_speaker_assignments_transcript_id", table_name="transcript_speaker_assignments")
    op.drop_table("transcript_speaker_assignments")
    op.drop_index("ix_transcript_segments_transcript_id", table_name="transcript_segments")
    op.drop_table("transcript_segments")
    op.drop_constraint(op.f("ck_transcripts_speaker_mapping_status_valid"), "transcripts", type_="check")
    op.drop_column("transcripts", "speaker_mapping_status")
    op.drop_column("recordings", "transcription_model")
