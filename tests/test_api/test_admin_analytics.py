from datetime import UTC, datetime, timedelta

import pytest

from src.models.database import NoteStatus, Recording, SttJob, UserRole


@pytest.mark.asyncio
async def test_admin_analytics_returns_phi_free_operational_aggregates(
    api,
    user_factory,
    encounter_factory,
    transcript_factory,
    note_factory,
    auth_headers,
    db_session,
):
    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    # Cửa sổ riêng để test không phụ thuộc các ca khám đang có trong DB dev.
    window_at = datetime(2099, 8, 31, 12, tzinfo=UTC)

    open_encounter = encounter_factory(doctor)
    open_encounter.occurred_at = window_at - timedelta(hours=4)
    closed_encounter = encounter_factory(doctor)
    closed_encounter.occurred_at = window_at - timedelta(days=1)
    closed_encounter.status = "closed"
    cancelled_encounter = encounter_factory(doctor)
    cancelled_encounter.occurred_at = window_at - timedelta(days=1)
    cancelled_encounter.status = "cancelled"
    db_session.commit()

    open_transcript = transcript_factory(open_encounter)
    transcript_factory(closed_encounter)
    note_factory(open_encounter, doctor)
    note_factory(closed_encounter, doctor, status=NoteStatus.APPROVED, signer=doctor)

    succeeded_recording = Recording(
        encounter_id=open_encounter.id,
        uploaded_by_user_id=doctor.id,
        storage_uri="analytics/succeeded.wav",
    )
    failed_recording = Recording(
        encounter_id=closed_encounter.id,
        uploaded_by_user_id=doctor.id,
        storage_uri="analytics/failed.wav",
    )
    db_session.add_all([succeeded_recording, failed_recording])
    db_session.flush()
    db_session.add_all(
        [
            SttJob(
                recording_id=succeeded_recording.id,
                transcript_id=open_transcript.id,
                status="succeeded",
                attempt_count=1,
                created_at=window_at,
            ),
            SttJob(
                recording_id=failed_recording.id,
                status="failed",
                attempt_count=1,
                error_code="provider_unavailable",
                created_at=window_at,
            ),
        ]
    )
    db_session.commit()

    response = await api.get(
        "/api/v1/admin/analytics",
        params={
            "from_at": (window_at - timedelta(days=7)).isoformat(),
            "to_at": (window_at + timedelta(hours=1)).isoformat(),
        },
        headers=await auth_headers(admin),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["encounters"] == {"total": 3, "open": 1, "closed": 1, "cancelled": 1}
    assert body["flow"] == {"encounters": 3, "ready_sources": 2, "drafted": 2, "signed": 1}
    assert body["pipeline"] == {"total": 2, "queued": 0, "processing": 0, "succeeded": 1, "failed": 1}
    assert body["failure_reasons"] == [{"code": "provider_unavailable", "count": 1}]
    # Backlog là ảnh chụp toàn hệ thống, không bị giới hạn bởi cửa sổ phân tích.
    assert body["backlog"]["total_open"] >= 1
    assert doctor.email not in response.text
    assert "Đau đầu" not in response.text
    assert "analytics/" not in response.text


@pytest.mark.asyncio
async def test_admin_analytics_rejects_clinicians_and_invalid_windows(
    api,
    user_factory,
    auth_headers,
):
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    now = datetime.now(UTC)
    params = {"from_at": (now - timedelta(days=7)).isoformat(), "to_at": now.isoformat()}

    denied = await api.get(
        "/api/v1/admin/analytics",
        params=params,
        headers=await auth_headers(clinician),
    )
    assert denied.status_code == 403

    backwards = await api.get(
        "/api/v1/admin/analytics",
        params={"from_at": now.isoformat(), "to_at": (now - timedelta(days=1)).isoformat()},
        headers=await auth_headers(admin),
    )
    assert backwards.status_code == 422

    too_wide = await api.get(
        "/api/v1/admin/analytics",
        params={"from_at": (now - timedelta(days=367)).isoformat(), "to_at": now.isoformat()},
        headers=await auth_headers(admin),
    )
    assert too_wide.status_code == 422
