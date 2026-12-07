import uuid
from datetime import UTC, datetime

from src.config import get_settings
from src.models.database import AuditAction, AuditLog
from src.services.audit import (
    UNSIGNED_LEGACY_HASH,
    audit_event_is_intact,
    audit_event_signature,
)


def _signature_kwargs(**overrides):
    base = {
        "action": AuditAction.CREATE_ENCOUNTER.value,
        "actor_user_id": uuid.UUID("11111111-1111-1111-1111-111111111111"),
        "target_type": "encounter",
        "target_id": uuid.UUID("22222222-2222-2222-2222-222222222222"),
        "note_id": None,
        "ip_address": "203.0.113.7",
        "changed_fields": None,
        "created_at": datetime(2026, 8, 4, 9, 0, tzinfo=UTC),
    }
    return base | overrides


def test_signature_is_deterministic_and_sha256_sized():
    assert audit_event_signature(**_signature_kwargs()) == audit_event_signature(**_signature_kwargs())
    assert len(audit_event_signature(**_signature_kwargs())) == 64


def test_signature_covers_ip_address_and_timestamp():
    """Bỏ hai trường này ra khỏi chữ ký là cho phép sửa lại đúng thứ kẻ xâm nhập muốn sửa."""
    baseline = audit_event_signature(**_signature_kwargs())

    assert audit_event_signature(**_signature_kwargs(ip_address="198.51.100.9")) != baseline
    assert audit_event_signature(**_signature_kwargs(created_at=datetime(2026, 8, 4, 9, 1, tzinfo=UTC))) != baseline
    assert audit_event_signature(**_signature_kwargs(changed_fields=["plan"])) != baseline
    assert audit_event_signature(**_signature_kwargs(action=AuditAction.SIGN_NOTE.value)) != baseline


def test_signature_depends_on_a_secret_that_does_not_live_in_the_database(monkeypatch):
    """Đây là điểm khác biệt so với SHA-256 trần: mọi đầu vào đều nằm sẵn trên chính dòng đó."""
    baseline = audit_event_signature(**_signature_kwargs())

    get_settings.cache_clear()
    monkeypatch.setenv("AUDIT_HMAC_SECRET", "a-different-audit-signing-key-value")
    try:
        assert audit_event_signature(**_signature_kwargs()) != baseline
    finally:
        get_settings.cache_clear()


def test_tampering_with_a_stored_row_is_detectable():
    fields = _signature_kwargs()
    event = AuditLog(
        actor_user_id=fields["actor_user_id"],
        action=fields["action"],
        target_type=fields["target_type"],
        target_id=fields["target_id"],
        note_id=None,
        ip_address=fields["ip_address"],
        changed_fields=None,
        created_at=fields["created_at"],
        payload_hash=audit_event_signature(**fields),
        legacy_action=None,
    )
    assert audit_event_is_intact(event) is True

    event.ip_address = "198.51.100.9"
    assert audit_event_is_intact(event) is False


def test_pre_bl061_rows_report_unknown_rather_than_failed():
    """Dòng cũ hơn cơ chế ký không thể ký ngược — báo 'không biết', không báo 'hỏng'."""
    legacy = AuditLog(
        actor_user_id=None,
        action=AuditAction.SYSTEM_MIGRATION.value,
        target_type="note",
        target_id=uuid.uuid4(),
        ip_address="unknown",
        payload_hash=UNSIGNED_LEGACY_HASH,
        created_at=datetime(2026, 8, 2, tzinfo=UTC),
        legacy_action="migration_20260802_03_signer_not_encounter_clinician",
    )
    assert audit_event_is_intact(legacy) is None
