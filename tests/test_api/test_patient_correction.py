"""`PATCH /patients/{id}` + `GET /patients/{id}/versions` — sửa PHI có versioning.

Hồ sơ y tế không được xoá (xem thảo luận dẫn tới việc bỏ hướng "xoá PHI" cũ):
bác sĩ gõ sai tên/ngày sinh thì sửa bằng cách tạo bản mới đè lên, bản cũ vẫn
tra được. Xem `src/services/patients.py::snapshot_patient`.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from src.models.database import AuditAction, AuditLog, UserRole

pytestmark = pytest.mark.asyncio


def patch_url(patient_id) -> str:
    return f"/api/v1/patients/{patient_id}"


def versions_url(patient_id) -> str:
    return f"/api/v1/patients/{patient_id}/versions"


async def test_update_lookup_locks_owned_patient_row_before_version_allocation():
    from src.api.patients import _get_owned_patient

    owner_id = uuid.uuid4()
    patient = SimpleNamespace(id=uuid.uuid4(), created_by_user_id=owner_id)
    user = SimpleNamespace(id=owner_id, role=UserRole.CLINICIAN.value)
    session = Mock()
    session.get.return_value = patient

    found = _get_owned_patient(patient.id, user, session, for_update=True)

    assert found is patient
    session.refresh.assert_called_once_with(patient, with_for_update=True)


async def test_owner_can_correct_a_typo_and_the_old_value_is_preserved(
    api, auth_headers, user_factory, patient_factory
):
    clinician = user_factory()
    patient = patient_factory(clinician)
    headers = await auth_headers(clinician)

    response = await api.patch(patch_url(patient.id), json={"legal_name": "Tên Đã Sửa Đúng"}, headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["legal_name"] == "Tên Đã Sửa Đúng"

    versions = await api.get(versions_url(patient.id), headers=headers)
    assert versions.status_code == 200, versions.text
    rows = versions.json()
    assert len(rows) == 1
    # Bản snapshot giữ TÊN CŨ (gõ sai), không phải tên vừa sửa.
    assert rows[0]["legal_name"] == "Bệnh nhân giả lập"
    assert rows[0]["version_number"] == 1


async def test_other_clinician_cannot_correct_someone_elses_patient(api, auth_headers, user_factory, patient_factory):
    owner = user_factory()
    intruder = user_factory()
    patient = patient_factory(owner)

    response = await api.patch(
        patch_url(patient.id), json={"legal_name": "Không được sửa"}, headers=await auth_headers(intruder)
    )

    assert response.status_code == 403, response.text


async def test_admin_cannot_correct_patient_info(api, auth_headers, user_factory, patient_factory):
    owner = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    patient = patient_factory(owner)

    response = await api.patch(
        patch_url(patient.id), json={"legal_name": "Admin không được ghi"}, headers=await auth_headers(admin)
    )

    assert response.status_code == 403, response.text


async def test_correcting_unknown_patient_is_404(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.patch(
        patch_url(uuid.uuid4()), json={"legal_name": "Ai đó"}, headers=await auth_headers(clinician)
    )

    assert response.status_code == 404, response.text


async def test_blank_name_is_rejected(api, auth_headers, user_factory, patient_factory):
    clinician = user_factory()
    patient = patient_factory(clinician)

    response = await api.patch(patch_url(patient.id), json={"legal_name": "   "}, headers=await auth_headers(clinician))

    assert response.status_code == 422, response.text


async def test_patch_with_no_actual_change_creates_no_version_or_audit_row(
    api, auth_headers, user_factory, patient_factory, db_session
):
    clinician = user_factory()
    patient = patient_factory(clinician)
    headers = await auth_headers(clinician)

    response = await api.patch(patch_url(patient.id), json={"legal_name": "Bệnh nhân giả lập"}, headers=headers)
    assert response.status_code == 200, response.text

    versions = await api.get(versions_url(patient.id), headers=headers)
    assert versions.json() == []

    events = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.EDIT_PATIENT, AuditLog.target_id == patient.id)
    ).all()
    assert list(events) == []


async def test_correction_writes_an_audit_row_without_phi(api, auth_headers, user_factory, patient_factory, db_session):
    clinician = user_factory()
    patient = patient_factory(clinician)

    response = await api.patch(
        patch_url(patient.id), json={"legal_name": "Vũ Thị Sửa Tên"}, headers=await auth_headers(clinician)
    )
    assert response.status_code == 200, response.text

    event = db_session.scalar(
        select(AuditLog).where(AuditLog.action == AuditAction.EDIT_PATIENT, AuditLog.target_id == patient.id)
    )
    assert event is not None
    assert event.actor_user_id == clinician.id
    assert "Vũ Thị Sửa Tên" not in f"{event.target_type} {event.payload_hash} {event.changed_fields}"


async def test_correcting_requires_authentication(api, user_factory, patient_factory):
    clinician = user_factory()
    patient = patient_factory(clinician)

    response = await api.patch(patch_url(patient.id), json={"legal_name": "Ai đó"})

    assert response.status_code == 401, response.text


async def test_clinician_with_assigned_encounter_can_read_versions_but_not_correct(
    api, auth_headers, user_factory, patient_factory, db_session
):
    """Đọc lịch sử theo phạm vi `_visible_patients` (rộng hơn); sửa thì chỉ người tạo."""
    from datetime import UTC, datetime

    from src.models.database import Encounter

    owner = user_factory()
    assigned = user_factory()
    patient = patient_factory(owner)
    encounter = Encounter(
        patient_id=patient.id,
        clinician_id=assigned.id,
        occurred_at=datetime.now(UTC),
        encounter_type="Khám mới",
    )
    db_session.add(encounter)
    db_session.commit()

    read = await api.get(versions_url(patient.id), headers=await auth_headers(assigned))
    assert read.status_code == 200, read.text

    write = await api.patch(
        patch_url(patient.id), json={"legal_name": "Không được"}, headers=await auth_headers(assigned)
    )
    assert write.status_code == 403, write.text


async def test_admin_cannot_read_patient_versions(api, auth_headers, user_factory, patient_factory):
    owner = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    patient = patient_factory(owner)

    response = await api.get(versions_url(patient.id), headers=await auth_headers(admin))

    assert response.status_code == 403, response.text
