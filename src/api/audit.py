"""Admin-only, read-only audit investigation API."""

import uuid

from fastapi import APIRouter, Depends, Query

from src.api.deps import DbSession, require_roles
from src.models.database import AuditAction, AuditLog, UserRole
from src.models.schemas import AuditLogResponse
from src.services.audit import list_audit_logs

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=list[AuditLogResponse], dependencies=[Depends(require_roles(UserRole.ADMIN))])
def read_audit_logs(
    session: DbSession,
    actor_user_id: uuid.UUID | None = None,
    note_id: uuid.UUID | None = None,
    action: AuditAction | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AuditLog]:
    return list_audit_logs(session, actor_user_id=actor_user_id, note_id=note_id, action=action, limit=limit)
