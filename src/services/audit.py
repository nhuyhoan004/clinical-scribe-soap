"""Append-only audit logging with deliberately PHI-free metadata."""

import hashlib
import hmac
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.models.database import AuditAction, AuditLog

# Bumped only when the set of signed fields changes; it is part of the signed
# payload so rows signed under different rules can never be confused.
AUDIT_SIGNATURE_VERSION = 1

# Rows written before BL-061 carry this instead of a signature. They predate the
# key, so they cannot be signed retroactively without inventing evidence.
UNSIGNED_LEGACY_HASH = "0" * 64


def _signing_key() -> bytes:
    """Derive the audit signing key, defaulting to the JWT secret.

    Kept separate so it can be rotated independently later; derived rather than
    used raw so that a leaked audit key does not hand over token signing too.
    """
    settings = get_settings()
    secret = settings.audit_hmac_secret or settings.jwt_secret_key
    return hashlib.sha256(f"bl061-audit-signature:{secret}".encode()).digest()


def audit_event_signature(
    *,
    action: str,
    actor_user_id: uuid.UUID | None,
    target_type: str,
    target_id: uuid.UUID,
    note_id: uuid.UUID | None,
    ip_address: str,
    changed_fields: Sequence[str] | None,
    created_at: datetime,
) -> str:
    """HMAC every stored field of an audit row.

    Two things matter here. First it is an HMAC, not a bare digest: every input
    is also stored in plaintext on the same row, so a plain SHA-256 would be
    recomputable by anyone able to edit that row and would prove nothing. The
    key lives in the environment, not the database, so write access to Postgres
    alone is not enough to forge a row. Second it covers `ip_address` and
    `created_at` as well — a signature that omits them lets those be rewritten
    freely, which are precisely the fields an intruder would want to change.
    """
    payload = {
        "action": str(action),
        "actor_user_id": str(actor_user_id) if actor_user_id is not None else None,
        "changed_fields": list(changed_fields) if changed_fields else None,
        "created_at": created_at.isoformat(),
        "ip_address": ip_address,
        "note_id": str(note_id) if note_id is not None else None,
        "schema_version": AUDIT_SIGNATURE_VERSION,
        "target_id": str(target_id),
        "target_type": target_type,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hmac.new(_signing_key(), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def audit_event_is_intact(event: AuditLog) -> bool | None:
    """Re-derive a row's signature. `None` means the row predates signing."""
    if event.legacy_action is not None or event.payload_hash == UNSIGNED_LEGACY_HASH:
        return None
    expected = audit_event_signature(
        action=event.action,
        actor_user_id=event.actor_user_id,
        target_type=event.target_type,
        target_id=event.target_id,
        note_id=event.note_id,
        ip_address=event.ip_address,
        changed_fields=event.changed_fields,
        created_at=event.created_at,
    )
    return hmac.compare_digest(expected, event.payload_hash)


def client_ip_address(request: Request) -> str:
    """Return the peer address recorded by the ASGI server.

    `X-Forwarded-For` is not read here on purpose. Uvicorn is started with
    `--proxy-headers --forwarded-allow-ips` (see `Dockerfile` and `render.yaml`),
    so it has already rewritten `request.client` from the header *only* when the
    connection came from a trusted proxy. Parsing the header again in
    application code would reintroduce the spoofable path that setting exists to
    close.
    """
    return request.client.host if request.client is not None else "unknown"


def append_audit_log(
    session: Session,
    *,
    actor_user_id: uuid.UUID | None,
    action: AuditAction,
    target_type: str,
    target_id: uuid.UUID,
    ip_address: str,
    note_id: uuid.UUID | None = None,
    changed_fields: Sequence[str] | None = None,
    now: datetime | None = None,
) -> AuditLog:
    """Add one event. There are deliberately no update or delete counterparts.

    Takes `ip_address` rather than a `Request` so that the auth service — which
    runs below the HTTP layer and is tested with a bare `Session` — can record
    events without importing the web framework.
    """
    created_at = now or datetime.now(UTC)
    fields = list(changed_fields) if changed_fields else None
    event = AuditLog(
        actor_user_id=actor_user_id,
        action=action.value,
        target_type=target_type,
        target_id=target_id,
        note_id=note_id,
        ip_address=ip_address,
        changed_fields=fields,
        created_at=created_at,
        payload_hash=audit_event_signature(
            action=action.value,
            actor_user_id=actor_user_id,
            target_type=target_type,
            target_id=target_id,
            note_id=note_id,
            ip_address=ip_address,
            changed_fields=fields,
            created_at=created_at,
        ),
    )
    session.add(event)
    return event


def list_audit_logs(
    session: Session,
    *,
    actor_user_id: uuid.UUID | None = None,
    note_id: uuid.UUID | None = None,
    action: AuditAction | None = None,
    limit: int = 100,
) -> list[AuditLog]:
    """Read-only investigation query, indexed by actor and note where supplied."""
    query = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    if actor_user_id is not None:
        query = query.where(AuditLog.actor_user_id == actor_user_id)
    if note_id is not None:
        query = query.where(AuditLog.note_id == note_id)
    if action is not None:
        query = query.where(AuditLog.action == action.value)
    return list(session.scalars(query).all())
