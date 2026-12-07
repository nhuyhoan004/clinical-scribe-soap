"""Admin-only operational analytics without clinical content or PHI."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.api.deps import DbSession, require_roles
from src.models.database import UserRole
from src.models.schemas import AdminAnalyticsResponse
from src.services.admin_analytics import build_admin_analytics

router = APIRouter(prefix="/admin/analytics", tags=["admin"])


@router.get(
    "",
    response_model=AdminAnalyticsResponse,
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
def read_admin_analytics(
    session: DbSession,
    from_at: datetime = Query(description="Inclusive start instant with timezone"),
    to_at: datetime = Query(description="Exclusive end instant with timezone"),
) -> AdminAnalyticsResponse:
    if from_at.utcoffset() is None or to_at.utcoffset() is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Khoảng thời gian phân tích phải kèm múi giờ",
        )
    if from_at >= to_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Thời điểm bắt đầu phải trước thời điểm kết thúc",
        )
    if to_at - from_at > timedelta(days=366):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Khoảng phân tích tối đa là 366 ngày",
        )

    return build_admin_analytics(
        session,
        from_at=from_at,
        to_at=to_at,
        now=datetime.now(UTC),
    )
