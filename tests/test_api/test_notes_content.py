"""Editor SOAP 4 khối — đọc/sửa nội dung note (BL-050)."""

import uuid

import pytest
from sqlalchemy import select

from src.models.database import AuditAction, AuditLog, NoteStatus, UserRole

pytestmark = pytest.mark.asyncio


async def test_owner_can_read_note_content(api, auth_headers, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.get(f"/api/v1/notes/{note.id}", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subjective"] == "Đau đầu 2 ngày."
    assert body["objective"] is None
    assert body["assessment"] is None
    assert body["plan"] is None
    assert body["status"] == "draft"


async def test_reading_note_content_requires_authentication(api, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.get(f"/api/v1/notes/{note.id}")

    assert response.status_code == 401, response.text


async def test_other_clinician_cannot_read_note_content(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)

    response = await api.get(f"/api/v1/notes/{note.id}", headers=await auth_headers(intruder))

    assert response.status_code == 403, response.text


async def test_admin_cannot_read_note_content(api, auth_headers, user_factory, encounter_factory, note_factory):
    """Note là bệnh án — admin chỉ tra audit metadata (ui-flow-wireframe mục 6)."""
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.get(f"/api/v1/notes/{note.id}", headers=await auth_headers(admin))

    assert response.status_code == 403, response.text


async def test_unknown_note_content_is_404(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.get(f"/api/v1/notes/{uuid.uuid4()}", headers=await auth_headers(clinician))

    assert response.status_code == 404, response.text


async def test_owner_can_update_one_soap_block_independently(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"objective": "Nhiệt độ 37.0C, không sốt."},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["objective"] == "Nhiệt độ 37.0C, không sốt."
    # Các khối khác không bị đụng tới.
    assert body["subjective"] == "Đau đầu 2 ngày."
    assert body["assessment"] is None
    assert body["plan"] is None


async def test_update_writes_audit_event_naming_only_the_changed_block(
    api, auth_headers, user_factory, encounter_factory, note_factory, db_session
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"plan": "Theo dõi thêm 3 ngày, tái khám nếu không đỡ."},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 200, response.text
    event = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == AuditAction.EDIT_NOTE,
            AuditLog.note_id == note.id,
        )
    )
    assert event is not None
    assert event.actor_user_id == clinician.id
    assert event.note_id == note.id
    assert event.changed_fields == ["plan"]
    # Audit row chỉ mang tên field, không mang nội dung bệnh án.
    persisted = f"{event.target_type} {event.changed_fields} {event.payload_hash}"
    assert "Theo dõi thêm 3 ngày" not in persisted


async def test_updating_with_unchanged_value_does_not_write_audit_event(
    api, auth_headers, user_factory, encounter_factory, note_factory, db_session
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"subjective": note.subjective},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 200, response.text
    events = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action == AuditAction.EDIT_NOTE,
            AuditLog.note_id == note.id,
        )
    ).all()
    assert list(events) == []


async def test_signed_note_is_locked_from_direct_edits(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    note = note_factory(encounter, clinician, status=NoteStatus.APPROVED, signer=clinician)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"plan": "Đổi thuốc."},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 409, response.text


async def test_other_clinician_cannot_update_note_content(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"plan": "Không phải note của tôi."},
        headers=await auth_headers(intruder),
    )

    assert response.status_code == 403, response.text


async def test_admin_cannot_update_note_content(api, auth_headers, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"plan": "Admin không được sửa bệnh án."},
        headers=await auth_headers(admin),
    )

    assert response.status_code == 403, response.text


async def test_updating_unknown_note_is_404(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.patch(
        f"/api/v1/notes/{uuid.uuid4()}",
        json={"plan": "..."},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 404, response.text


async def test_updating_note_requires_authentication(api, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.patch(f"/api/v1/notes/{note.id}", json={"plan": "..."})

    assert response.status_code == 401, response.text


async def test_update_rejects_oversized_block(api, auth_headers, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"plan": "x" * 20001},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text
