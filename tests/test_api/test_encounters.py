"""BL-010: tạo/sửa ca khám — dùng lại kiểm quyền của BL-004."""

import uuid
from datetime import UTC, date, datetime

import pytest

from src.models.database import UserRole


def _iso_now() -> str:
    return datetime.now(UTC).isoformat()


# ---- POST /encounters -------------------------------------------------------


@pytest.mark.asyncio
async def test_clinician_creates_encounter_for_existing_patient(api, user_factory, patient_factory, auth_headers):
    doctor = user_factory()
    patient = patient_factory(doctor)

    response = await api.post(
        "/api/v1/encounters",
        json={"patient_id": str(patient.id), "occurred_at": _iso_now(), "encounter_type": "Khám mới"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["patient_id"] == str(patient.id)
    assert body["clinician_id"] == str(doctor.id)
    assert body["status"] == "open"


@pytest.mark.asyncio
async def test_create_encounter_ignores_clinician_id_in_body(api, user_factory, patient_factory, auth_headers):
    """Body không có field `clinician_id` trong schema — dù gửi lên vẫn bị bỏ qua,
    ca khám luôn thuộc về chủ token, không thể tự gán cho bác sĩ khác."""
    doctor = user_factory()
    someone_else = user_factory()
    patient = patient_factory(doctor)

    response = await api.post(
        "/api/v1/encounters",
        json={
            "patient_id": str(patient.id),
            "occurred_at": _iso_now(),
            "encounter_type": "Khám mới",
            "clinician_id": str(someone_else.id),
        },
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 201, response.text
    assert response.json()["clinician_id"] == str(doctor.id)


@pytest.mark.asyncio
async def test_create_encounter_with_missing_patient_returns_404(api, user_factory, auth_headers):
    doctor = user_factory()

    response = await api.post(
        "/api/v1/encounters",
        json={"patient_id": str(uuid.uuid4()), "occurred_at": _iso_now(), "encounter_type": "Khám mới"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_admin_cannot_create_encounter(api, user_factory, patient_factory, auth_headers):
    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    patient = patient_factory(doctor)

    response = await api.post(
        "/api/v1/encounters",
        json={"patient_id": str(patient.id), "occurred_at": _iso_now(), "encounter_type": "Khám mới"},
        headers=await auth_headers(admin),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_create_encounter_requires_auth(api):
    response = await api.post(
        "/api/v1/encounters",
        json={"patient_id": str(uuid.uuid4()), "occurred_at": _iso_now(), "encounter_type": "Khám mới"},
    )

    assert response.status_code == 401


# ---- PATCH /encounters/{id} --------------------------------------------------


@pytest.mark.asyncio
async def test_clinician_updates_own_encounter(api, user_factory, encounter_factory, auth_headers):
    doctor = user_factory()
    encounter = encounter_factory(doctor)

    response = await api.patch(
        f"/api/v1/encounters/{encounter.id}",
        json={"status": "closed", "encounter_type": "Tái khám"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "closed"
    assert body["encounter_type"] == "Tái khám"


@pytest.mark.asyncio
async def test_clinician_cannot_update_another_clinicians_encounter(api, user_factory, encounter_factory, auth_headers):
    doctor_a = user_factory()
    doctor_b = user_factory()
    encounter_of_b = encounter_factory(doctor_b)

    response = await api.patch(
        f"/api/v1/encounters/{encounter_of_b.id}",
        json={"status": "cancelled"},
        headers=await auth_headers(doctor_a),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_update_encounter(api, user_factory, encounter_factory, auth_headers):
    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(doctor)

    response = await api.patch(
        f"/api/v1/encounters/{encounter.id}",
        json={"status": "cancelled"},
        headers=await auth_headers(admin),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_update_unknown_encounter_returns_404(api, user_factory, auth_headers):
    doctor = user_factory()

    response = await api.patch(
        f"/api/v1/encounters/{uuid.uuid4()}",
        json={"status": "cancelled"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_update_encounter_rejects_invalid_status(api, user_factory, encounter_factory, auth_headers):
    doctor = user_factory()
    encounter = encounter_factory(doctor)

    response = await api.patch(
        f"/api/v1/encounters/{encounter.id}",
        json={"status": "not-a-real-status"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_update_encounter_rejects_reopening_when_note_signed(
    api, user_factory, encounter_factory, note_factory, auth_headers, db_session
):
    from src.models.database import NoteStatus

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    encounter.status = "closed"

    # Dùng `note_factory` thay vì tự dựng Note().
    #
    # Bản cũ dựng tay và thiếu `patient_id` lẫn `author_id` — cả hai đều NOT NULL
    # từ migration 20260730_01 — nên INSERT đổ với NotNullViolation trước khi test
    # kiểm tra được điều nó muốn kiểm tra. Lỗi này sống sót vì chưa có pipeline nào
    # chạy tới đây: GitHub Actions bị chặn bởi billing, còn Jenkins chưa gác main.
    #
    # Đi qua factory thì lần sau schema đổi chỉ phải sửa một chỗ.
    note_factory(encounter, doctor, status=NoteStatus.APPROVED, signer=doctor)
    db_session.commit()

    response = await api.patch(
        f"/api/v1/encounters/{encounter.id}",
        json={"status": "open"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 409
    assert "ký duyệt" in response.json()["detail"]


# ---- GET /encounters/{id} — patient_gender / patient_age --------------------


@pytest.mark.asyncio
async def test_clinician_sees_patient_gender_and_age(api, user_factory, encounter_factory, auth_headers, db_session):
    from src.models.database import Patient

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    patient = db_session.get(Patient, encounter.patient_id)
    patient.gender = "female"
    patient.date_of_birth = date(2000, 1, 1)
    db_session.commit()

    response = await api.get(f"/api/v1/encounters/{encounter.id}", headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["patient_gender"] == "female"
    assert isinstance(body["patient_age"], int)
    assert body["patient_date_of_birth"] == "2000-01-01"


@pytest.mark.asyncio
async def test_admin_sees_gender_but_not_age_or_date_of_birth(
    api, user_factory, encounter_factory, auth_headers, db_session
):
    """`gender` không phải PHI; `date_of_birth`/tuổi suy từ nó THÌ là PHI."""
    from src.models.database import Patient

    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(doctor)
    patient = db_session.get(Patient, encounter.patient_id)
    patient.gender = "male"
    patient.date_of_birth = date(1990, 5, 20)
    db_session.commit()

    response = await api.get(f"/api/v1/encounters/{encounter.id}", headers=await auth_headers(admin))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["patient_gender"] == "male"
    assert body["patient_age"] is None
    assert body["patient_date_of_birth"] is None
    assert body["patient_name"] is None
