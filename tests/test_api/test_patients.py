"""`GET /patients` — nguồn cho danh sách chọn khi tạo ca khám.

Không có route này thì giao diện phải bắt bác sĩ gõ tay UUID bệnh nhân, tức là
không tạo được ca khám mới trên thực tế.
"""

import uuid

import pytest
from sqlalchemy import select

from src.models.database import AuditAction, AuditLog, Patient, UserRole

pytestmark = pytest.mark.asyncio


async def test_clinician_sees_patients_they_created(api, auth_headers, user_factory, patient_factory):
    clinician = user_factory()
    patient = patient_factory(clinician)

    response = await api.get("/api/v1/patients", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    rows = {item["id"]: item for item in response.json()}
    assert str(patient.id) in rows
    row = rows[str(patient.id)]
    assert row["patient_identifier"] == patient.patient_identifier
    # Đủ để dựng danh sách chọn: có tên thật, không phải UUID.
    assert row["legal_name"] == "Bệnh nhân giả lập"


async def test_clinician_does_not_see_other_clinicians_patients(api, auth_headers, user_factory, patient_factory):
    """`database_guide.md` mục 7: quyền của clinician trên `patients` là `C R U (mình)`."""
    owner = user_factory()
    other = user_factory()
    theirs = patient_factory(owner)

    response = await api.get("/api/v1/patients", headers=await auth_headers(other))

    assert response.status_code == 200, response.text
    assert str(theirs.id) not in {item["id"] for item in response.json()}


async def test_clinician_sees_patient_of_an_encounter_assigned_to_them(
    api, auth_headers, user_factory, encounter_factory
):
    """Bệnh nhân người khác tạo nhưng mình đang có ca khám thì vẫn phải thấy.

    Không mở thêm gì: `GET /encounters` đã trả `patient_name` của đúng bệnh nhân
    đó. Thiếu mệnh đề này thì bác sĩ được giao ca khám sẽ thấy danh sách rỗng.
    """
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.get("/api/v1/patients", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    assert str(encounter.patient_id) in {item["id"] for item in response.json()}


async def test_admin_gets_metadata_without_phi(api, auth_headers, user_factory, patient_factory):
    """Admin: `R metadata, không PHI`. `legal_name` và `date_of_birth` phải bị bỏ hẳn."""
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    patient = patient_factory(clinician)

    response = await api.get("/api/v1/patients", headers=await auth_headers(admin))

    assert response.status_code == 200, response.text
    rows = {item["id"]: item for item in response.json()}
    # Admin thấy được bệnh nhân của mọi bác sĩ — nhưng không thấy PHI.
    assert str(patient.id) in rows
    row = rows[str(patient.id)]
    assert row["legal_name"] is None
    assert row["date_of_birth"] is None
    # Mã hồ sơ không phải PHI nên vẫn gửi, để admin còn đối chiếu được.
    assert row["patient_identifier"] == patient.patient_identifier
    # Và tên không lọt ra ở bất kỳ chỗ nào khác của response.
    assert "Bệnh nhân giả lập" not in response.text


async def test_listing_patients_requires_authentication(api):
    response = await api.get("/api/v1/patients")

    assert response.status_code == 401, response.text


async def test_patients_are_ordered_by_identifier(api, auth_headers, user_factory, patient_factory):
    """Thứ tự cố định để danh sách chọn không nhảy giữa hai lần mở."""
    clinician = user_factory()
    for _ in range(4):
        patient_factory(clinician)

    response = await api.get("/api/v1/patients", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    identifiers = [item["patient_identifier"] for item in response.json()]
    assert identifiers == sorted(identifiers)


async def test_created_encounter_uses_a_patient_from_the_list(api, auth_headers, user_factory, patient_factory):
    """Vòng khép kín: mã lấy từ danh sách phải tạo được ca khám ngay."""
    clinician = user_factory()
    patient_factory(clinician)
    headers = await auth_headers(clinician)

    listed = await api.get("/api/v1/patients", headers=headers)
    assert listed.status_code == 200, listed.text
    patient_id = listed.json()[0]["id"]

    created = await api.post(
        "/api/v1/encounters",
        json={
            "patient_id": patient_id,
            "occurred_at": "2026-08-13T09:00:00+00:00",
            "encounter_type": "Khám mới",
        },
        headers=headers,
    )

    assert created.status_code == 201, created.text
    assert created.json()["patient_id"] == patient_id


# ---- POST /patients ----------------------------------------------------------


async def test_creating_a_patient_returns_201_and_a_generated_identifier(api, auth_headers, user_factory, db_session):
    clinician = user_factory()

    response = await api.post(
        "/api/v1/patients",
        json={"legal_name": "Nguyễn Văn Mới", "gender": "male"},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["legal_name"] == "Nguyễn Văn Mới"
    assert body["gender"] == "male"
    assert body["reused"] is False
    # Mã hồ sơ do máy chủ sinh: người tiếp nhận không phải nghĩ ra mã.
    assert body["patient_identifier"].startswith("BN-")
    saved = db_session.get(Patient, uuid.UUID(body["id"]))
    assert saved is not None
    assert saved.created_by_user_id == clinician.id


async def test_creating_the_same_name_twice_reuses_the_existing_record(api, auth_headers, user_factory):
    """Đây là hành vi được yêu cầu: gõ lại tên cũ thì ghi nhận bệnh nhân đã có."""
    clinician = user_factory()
    headers = await auth_headers(clinician)

    first = await api.post("/api/v1/patients", json={"legal_name": "Trần Thị Trùng"}, headers=headers)
    assert first.status_code == 201, first.text

    second = await api.post("/api/v1/patients", json={"legal_name": "Trần Thị Trùng"}, headers=headers)

    # 200, không phải 201 — phía gọi phân biệt được mà không cần đọc body.
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["reused"] is True


async def test_name_match_ignores_case_and_repeated_spaces(api, auth_headers, user_factory):
    clinician = user_factory()
    headers = await auth_headers(clinician)

    first = await api.post("/api/v1/patients", json={"legal_name": "Lê Văn Cách"}, headers=headers)
    assert first.status_code == 201, first.text

    again = await api.post("/api/v1/patients", json={"legal_name": "  lê  văn   CÁCH "}, headers=headers)

    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]


async def test_reuse_does_not_reach_across_clinicians(api, auth_headers, user_factory):
    """Bệnh nhân của bác sĩ khác không đọc được, nên cũng không được dùng lại."""
    owner = user_factory()
    other = user_factory()

    mine = await api.post("/api/v1/patients", json={"legal_name": "Phạm Trùng Tên"}, headers=await auth_headers(owner))
    assert mine.status_code == 201, mine.text

    theirs = await api.post(
        "/api/v1/patients", json={"legal_name": "Phạm Trùng Tên"}, headers=await auth_headers(other)
    )

    assert theirs.status_code == 201, theirs.text
    assert theirs.json()["id"] != mine.json()["id"]


async def test_existing_identifier_is_reused_without_creating(api, auth_headers, user_factory, patient_factory):
    clinician = user_factory()
    patient = patient_factory(clinician)

    response = await api.post(
        "/api/v1/patients",
        json={"legal_name": "Tên khác hoàn toàn", "patient_identifier": patient.patient_identifier},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(patient.id)
    assert response.json()["reused"] is True
    # KHÔNG đổi tên hồ sơ cũ theo tên vừa gửi lên.
    assert response.json()["legal_name"] == "Bệnh nhân giả lập"


async def test_creating_a_patient_writes_an_audit_row(api, auth_headers, user_factory, db_session):
    clinician = user_factory()

    response = await api.post(
        "/api/v1/patients", json={"legal_name": "Vũ Thị Ghi Sổ"}, headers=await auth_headers(clinician)
    )

    assert response.status_code == 201, response.text
    event = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == AuditAction.CREATE_PATIENT,
            AuditLog.actor_user_id == clinician.id,
        )
    )
    assert event is not None
    assert event.actor_user_id == clinician.id
    assert event.target_id == uuid.UUID(response.json()["id"])
    # Tên bệnh nhân là PHI: không được nằm trong dòng audit.
    assert "Vũ Thị Ghi Sổ" not in f"{event.target_type} {event.payload_hash} {event.changed_fields}"


async def test_reusing_does_not_write_an_audit_row(api, auth_headers, user_factory, db_session):
    """Dùng lại hồ sơ không phải một lần tạo — ghi vào sẽ làm nhật ký nói sai số hồ sơ."""
    clinician = user_factory()
    headers = await auth_headers(clinician)
    await api.post("/api/v1/patients", json={"legal_name": "Đỗ Văn Một Lần"}, headers=headers)

    await api.post("/api/v1/patients", json={"legal_name": "Đỗ Văn Một Lần"}, headers=headers)

    rows = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action == AuditAction.CREATE_PATIENT,
            AuditLog.actor_user_id == clinician.id,
        )
    ).all()
    assert len(list(rows)) == 1


async def test_admin_cannot_create_a_patient(api, auth_headers, user_factory):
    """`legal_name` là PHI; admin chỉ đọc metadata."""
    admin = user_factory(role=UserRole.ADMIN)

    response = await api.post(
        "/api/v1/patients", json={"legal_name": "Không được ghi"}, headers=await auth_headers(admin)
    )

    assert response.status_code == 403, response.text


async def test_blank_name_is_rejected(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.post("/api/v1/patients", json={"legal_name": "   "}, headers=await auth_headers(clinician))

    assert response.status_code == 422, response.text


async def test_creating_a_patient_requires_authentication(api):
    response = await api.post("/api/v1/patients", json={"legal_name": "Ai đó"})

    assert response.status_code == 401, response.text


async def test_new_patient_appears_in_the_list_and_can_open_an_encounter(api, auth_headers, user_factory):
    """Vòng khép kín của luồng demo: nhập tên → có hồ sơ → tạo được ca khám."""
    clinician = user_factory()
    headers = await auth_headers(clinician)

    created = await api.post("/api/v1/patients", json={"legal_name": "Hoàng Văn Demo"}, headers=headers)
    assert created.status_code == 201, created.text
    patient_id = created.json()["id"]

    listed = await api.get("/api/v1/patients", headers=headers)
    assert patient_id in {item["id"] for item in listed.json()}

    encounter = await api.post(
        "/api/v1/encounters",
        json={"patient_id": patient_id, "occurred_at": "2026-08-13T09:00:00+00:00", "encounter_type": "Khám mới"},
        headers=headers,
    )
    assert encounter.status_code == 201, encounter.text
    assert encounter.json()["patient_name"] == "Hoàng Văn Demo"
