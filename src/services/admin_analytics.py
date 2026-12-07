"""PHI-free operational aggregates for the administrator dashboard."""

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import Select, distinct, func, select
from sqlalchemy.orm import Session

from src.models.database import Encounter, Note, NoteStatus, SttJob, Transcript
from src.models.schemas import (
    AdminAnalyticsBacklog,
    AdminAnalyticsEncounterCounts,
    AdminAnalyticsFailureReason,
    AdminAnalyticsFlow,
    AdminAnalyticsPipeline,
    AdminAnalyticsResponse,
)


def _count(session: Session, statement: Select[tuple[int]]) -> int:
    return int(session.scalar(statement) or 0)


def classify_backlog(occurred_times: Iterable[datetime], *, now: datetime) -> AdminAnalyticsBacklog:
    """Group open encounters into mutually exclusive operational age bands."""

    counts = {"under_24h": 0, "days_1_2": 0, "days_3_7": 0, "over_7_days": 0}
    for occurred_at in occurred_times:
        age_days = max(0.0, (now - occurred_at).total_seconds() / 86_400)
        if age_days < 1:
            counts["under_24h"] += 1
        elif age_days < 3:
            counts["days_1_2"] += 1
        elif age_days < 8:
            counts["days_3_7"] += 1
        else:
            counts["over_7_days"] += 1

    return AdminAnalyticsBacklog(total_open=sum(counts.values()), **counts)


def build_admin_analytics(
    session: Session,
    *,
    from_at: datetime,
    to_at: datetime,
    now: datetime,
) -> AdminAnalyticsResponse:
    """Aggregate counts only; no patient name, transcript, note text or filename leaves this boundary."""

    encounter_window = (
        Encounter.deleted_at.is_(None),
        Encounter.occurred_at >= from_at,
        Encounter.occurred_at < to_at,
    )
    encounter_counts = {"open": 0, "closed": 0, "cancelled": 0}
    for status, count in session.execute(
        select(Encounter.status, func.count(Encounter.id)).where(*encounter_window).group_by(Encounter.status)
    ).all():
        if status in encounter_counts:
            encounter_counts[status] = int(count)

    total_encounters = sum(encounter_counts.values())
    ready_sources = _count(
        session,
        select(func.count(distinct(Transcript.encounter_id)))
        .join(Encounter, Encounter.id == Transcript.encounter_id)
        .where(*encounter_window, Transcript.processing_status == "ready"),
    )
    drafted = _count(
        session,
        select(func.count(distinct(Note.encounter_id)))
        .join(Encounter, Encounter.id == Note.encounter_id)
        .where(*encounter_window, Note.deleted_at.is_(None)),
    )
    signed = _count(
        session,
        select(func.count(distinct(Note.encounter_id)))
        .join(Encounter, Encounter.id == Note.encounter_id)
        .where(*encounter_window, Note.deleted_at.is_(None), Note.status == NoteStatus.APPROVED),
    )

    pipeline_counts = {"queued": 0, "processing": 0, "succeeded": 0, "failed": 0}
    job_window = (SttJob.created_at >= from_at, SttJob.created_at < to_at)
    for status, count in session.execute(
        select(SttJob.status, func.count(SttJob.id)).where(*job_window).group_by(SttJob.status)
    ).all():
        if status in pipeline_counts:
            pipeline_counts[status] = int(count)

    failure_reasons = [
        AdminAnalyticsFailureReason(code=code or "unknown", count=int(count))
        for code, count in session.execute(
            select(SttJob.error_code, func.count(SttJob.id))
            .where(*job_window, SttJob.status == "failed")
            .group_by(SttJob.error_code)
            .order_by(func.count(SttJob.id).desc(), SttJob.error_code)
        ).all()
    ]
    open_times = session.scalars(
        select(Encounter.occurred_at).where(
            Encounter.deleted_at.is_(None),
            Encounter.status == "open",
        )
    ).all()

    return AdminAnalyticsResponse(
        from_at=from_at,
        to_at=to_at,
        generated_at=now,
        encounters=AdminAnalyticsEncounterCounts(total=total_encounters, **encounter_counts),
        flow=AdminAnalyticsFlow(
            encounters=total_encounters,
            ready_sources=ready_sources,
            drafted=drafted,
            signed=signed,
        ),
        pipeline=AdminAnalyticsPipeline(total=sum(pipeline_counts.values()), **pipeline_counts),
        failure_reasons=failure_reasons,
        backlog=classify_backlog(open_times, now=now),
    )


__all__ = ["build_admin_analytics", "classify_backlog"]
