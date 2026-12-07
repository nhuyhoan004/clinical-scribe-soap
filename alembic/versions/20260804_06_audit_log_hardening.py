"""BL-061 follow-up: restore the auth trail, re-add PHI-safe `changed_fields`,
and bring `audit_logs` back onto the project's schema conventions.

This revision is written to be idempotent across two starting points, because
`20260804_05` was edited after it had already been applied on some machines:

  * databases that ran the *original* `05` have a native `audit_action` enum, no
    `legacy_action` / `legacy_metadata`, and no `changed_fields`;
  * databases that ran the *corrected* `05` already have all of those.

Both converge on the same final shape here. `IF EXISTS` / `IF NOT EXISTS` guards
carry that, not because the DDL is speculative but because the starting state
genuinely differs between developers.
"""

from alembic import op

revision = "20260804_06"
down_revision = "20260804_05"
branch_labels = None
depends_on = None


# Every event the application may record. Authentication events are back in the
# list: BL-004 recorded failed logins, lockouts and refresh-token reuse, and
# dropping them meant a password-guessing run against a clinician account left
# no trace anywhere. Reuse detection in particular is the only signal the system
# has that a refresh token was stolen.
AUDIT_ACTIONS = (
    "encounter.create",
    "agent.run",
    "note.edit",
    "icd.approve",
    "icd.reject",
    "note.sign",
    "auth.login_succeeded",
    "auth.login_failed",
    "auth.login_locked",
    "auth.logout",
    "auth.refresh_reuse_detected",
    "system.migration",
)

# `changed_fields` answers "which sections did this clinician edit" without
# exposing what they wrote. The allow-list is what makes that guarantee
# enforceable rather than a convention someone eventually breaks.
CHANGED_FIELD_NAMES = (
    "subjective",
    "objective",
    "assessment",
    "plan",
    "status",
    "note_type",
    "signed_at",
    "signed_by_user_id",
)


def _sql_string_array(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    # Back off the native enum. The convention documented in
    # docs/architecture/database_guide.md reserves native enums for
    # `notes.status`; an enum cannot drop a value once added, and the audit
    # vocabulary grows with every workflow that lands.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'audit_logs'
                  AND column_name = 'action'
                  AND udt_name = 'audit_action'
            ) THEN
                ALTER TABLE audit_logs
                ALTER COLUMN action TYPE varchar(100) USING action::text;
            END IF;
        END $$
        """
    )
    op.execute("DROP TYPE IF EXISTS audit_action")

    op.execute("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS legacy_action varchar(100)")
    op.execute("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS legacy_metadata jsonb")
    op.execute("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS changed_fields text[]")

    op.create_check_constraint(
        "action_valid",
        "audit_logs",
        f"action IN ({_sql_string_array(AUDIT_ACTIONS)})",
    )
    op.create_check_constraint(
        "changed_fields_allowlisted",
        "audit_logs",
        f"changed_fields IS NULL OR changed_fields <@ ARRAY[{_sql_string_array(CHANGED_FIELD_NAMES)}]::text[]",
    )
    # Freezes the legacy free-form column: a row without `legacy_action` is a
    # row this application wrote, and it may not carry arbitrary JSON.
    op.create_check_constraint(
        "legacy_metadata_only_on_legacy_rows",
        "audit_logs",
        "legacy_metadata IS NULL OR legacy_action IS NOT NULL",
    )

    # `SET NULL` could not work here anyway: it issues an UPDATE against
    # `audit_logs`, which the append-only trigger rejects, so deleting any user
    # who had ever acted would fail with a confusing 55000. RESTRICT states the
    # real rule — accounts are deactivated (`users.is_active`), never deleted —
    # and matches the RESTRICT default used across this schema.
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS fk_audit_logs_actor_user_id_users")
    op.create_foreign_key(
        op.f("fk_audit_logs_actor_user_id_users"),
        "audit_logs",
        "users",
        ["actor_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS fk_audit_logs_actor_user_id_users")
    op.create_foreign_key(
        op.f("fk_audit_logs_actor_user_id_users"),
        "audit_logs",
        "users",
        ["actor_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint(op.f("ck_audit_logs_legacy_metadata_only_on_legacy_rows"), "audit_logs", type_="check")
    op.drop_constraint(op.f("ck_audit_logs_changed_fields_allowlisted"), "audit_logs", type_="check")
    op.drop_constraint(op.f("ck_audit_logs_action_valid"), "audit_logs", type_="check")

    # The columns stay. They hold pre-BL-061 events that only exist here, and a
    # downgrade is not a licence to delete them. Databases that arrived from the
    # original `05` therefore settle on the corrected `05` shape rather than
    # returning to the native enum — recorded here so nobody reads a rollback as
    # a way back to that state.
