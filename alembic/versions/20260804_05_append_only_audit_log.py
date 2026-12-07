"""BL-061: make the existing audit log PHI-free and append-only.

The prior BL-003 schema included a separate PHI-bearing audit payload table.
That arrangement conflicts with BL-061's stricter rule that audit storage must
not contain plaintext PHI, so this migration removes that table.

Nothing that was already written to `audit_logs` is destroyed. An audit log
that rewrites its own history is worse than no audit log at all, so the
pre-BL-061 event names move to `legacy_action` and the old free-form
`request_metadata` is renamed to `legacy_metadata` rather than dropped. Both
columns are frozen: `20260804_06` adds the CHECK that stops new rows from
writing to them.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20260804_05"
down_revision = "20260802_04"
branch_labels = None
depends_on = None


_LEGACY_ACTION_MAPPING = """
    UPDATE audit_logs
    SET action = CASE
        WHEN action IN (
            'encounter.create', 'agent.run', 'note.edit', 'icd.approve', 'icd.reject',
            'note.sign', 'auth.login_succeeded', 'auth.login_failed', 'auth.login_locked',
            'auth.logout', 'auth.refresh_reuse_detected', 'system.migration'
        ) THEN action
        WHEN action = 'login_succeeded' THEN 'auth.login_succeeded'
        WHEN action = 'login_failed' THEN 'auth.login_failed'
        WHEN action = 'login_locked' THEN 'auth.login_locked'
        WHEN action = 'logout' THEN 'auth.logout'
        WHEN action = 'refresh_token_reuse_detected' THEN 'auth.refresh_reuse_detected'
        ELSE 'system.migration'
    END
"""


def upgrade() -> None:
    # `action` deliberately stays VARCHAR + CHECK (the constraint arrives in
    # `20260804_06`). The project convention reserves native enums for
    # `notes.status` alone, because a native enum cannot drop a value once
    # added and the audit vocabulary is the set most likely to keep growing.
    op.add_column("audit_logs", sa.Column("legacy_action", sa.String(length=100), nullable=True))
    op.execute("UPDATE audit_logs SET legacy_action = action WHERE legacy_action IS NULL")
    op.execute(_LEGACY_ACTION_MAPPING)

    op.drop_table("audit_log_payloads")
    op.drop_index("ix_audit_logs_resource_created_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_actor_created_at", table_name="audit_logs")
    op.alter_column("audit_logs", "resource_type", new_column_name="target_type")
    op.alter_column("audit_logs", "resource_id", new_column_name="target_id")
    op.alter_column("audit_logs", "request_metadata", new_column_name="legacy_metadata")

    # `changed_fields` only ever held field *names*, never values. Keep it, but
    # move it to a real text[] so `20260804_06` can constrain its contents to an
    # allow-list — something a free-form JSONB column cannot express.
    # `ALTER ... USING` không nhận subquery, nên không dùng được
    # `jsonb_array_elements_text`: đổi dấu ngoặc của JSON array thành dấu ngoặc
    # của array literal rồi ép kiểu là phép biến đổi tương đương mà thuần biểu thức.
    op.execute(
        """
        ALTER TABLE audit_logs
        ALTER COLUMN changed_fields TYPE text[]
        USING CASE
            WHEN changed_fields IS NULL THEN NULL
            ELSE translate(changed_fields::text, '[]', '{}')::text[]
        END
        """
    )

    op.add_column("audit_logs", sa.Column("note_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("audit_logs", sa.Column("ip_address", sa.String(length=45), nullable=True))
    op.add_column("audit_logs", sa.Column("payload_hash", sa.String(length=64), nullable=True))
    op.create_foreign_key(
        op.f("fk_audit_logs_note_id_notes"), "audit_logs", "notes", ["note_id"], ["id"], ondelete="RESTRICT"
    )

    op.execute(
        """
        UPDATE audit_logs
        SET note_id = target_id
        WHERE target_type = 'note'
          AND EXISTS (SELECT 1 FROM notes WHERE notes.id = audit_logs.target_id)
        """
    )
    op.execute("UPDATE audit_logs SET ip_address = 'unknown' WHERE ip_address IS NULL")
    # Legacy rows predate the signing scheme and cannot be signed retroactively:
    # the HMAC key never covered them. An all-zero hash is the explicit marker
    # for "unsigned", and `legacy_action IS NOT NULL` identifies those rows.
    op.execute("UPDATE audit_logs SET payload_hash = repeat('0', 64) WHERE payload_hash IS NULL")
    op.alter_column("audit_logs", "ip_address", nullable=False)
    op.alter_column("audit_logs", "payload_hash", nullable=False)
    op.create_index("ix_audit_logs_note_id_created_at", "audit_logs", ["note_id", "created_at"])
    op.create_index("ix_audit_logs_actor_user_id_created_at", "audit_logs", ["actor_user_id", "created_at"])
    op.create_index("ix_audit_logs_target_created_at", "audit_logs", ["target_type", "target_id", "created_at"])

    op.execute(
        """
        CREATE FUNCTION audit_logs_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only'
                USING ERRCODE = '55000';
        END;
        $$;
        CREATE TRIGGER trg_audit_logs_append_only
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION audit_logs_reject_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_reject_mutation()")
    op.drop_index("ix_audit_logs_target_created_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_actor_user_id_created_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_note_id_created_at", table_name="audit_logs")
    op.drop_constraint(op.f("fk_audit_logs_note_id_notes"), "audit_logs", type_="foreignkey")
    op.drop_column("audit_logs", "payload_hash")
    op.drop_column("audit_logs", "ip_address")
    op.drop_column("audit_logs", "note_id")

    op.execute(
        """
        ALTER TABLE audit_logs
        ALTER COLUMN changed_fields TYPE jsonb
        USING CASE
            WHEN changed_fields IS NULL THEN NULL
            ELSE to_jsonb(changed_fields)
        END
        """
    )
    op.alter_column("audit_logs", "legacy_metadata", new_column_name="request_metadata")
    op.alter_column("audit_logs", "target_id", new_column_name="resource_id")
    op.alter_column("audit_logs", "target_type", new_column_name="resource_type")

    # `legacy_action` is what makes this reversible: the original event names
    # were preserved on upgrade, so they can be put back exactly.
    op.execute("UPDATE audit_logs SET action = legacy_action WHERE legacy_action IS NOT NULL")
    op.drop_column("audit_logs", "legacy_action")

    op.create_index("ix_audit_logs_actor_created_at", "audit_logs", ["actor_user_id", "created_at"])
    op.create_index("ix_audit_logs_resource_created_at", "audit_logs", ["resource_type", "resource_id", "created_at"])
    op.create_table(
        "audit_log_payloads",
        sa.Column("audit_log_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["audit_log_id"], ["audit_logs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("audit_log_id"),
    )
