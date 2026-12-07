"""Checklist trường còn thiếu (BL-053)."""

import uuid

import pytest

from src.models.database import MissingFieldSeverity, UserRole

SIGN_PAYLOAD = {"reviewed_content": True, "reviewed_icd": True}


def checklist_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/checklist"


def acknowledge_url(note_id, item_id) -> str:
    return f"/api/v1/notes/{note_id}/checklist/{item_id}/acknowledge"


def sign_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/sign"


@pytest.mark.asyncio
async def test_checklist_lists_pending_items_with_the_reason(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    missing_field_factory(note, field="di_ung", reason="Không nhắc tới trong transcript")
    missing_field_factory(note, field="sinh_hieu")

    response = await api.get(checklist_url(note.id), headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["pending_count"] == 2
    assert body["acknowledged_count"] == 0
    assert body["all_acknowledged"] is False
    assert {item["field"] for item in body["items"]} == {"di_ung", "sinh_hieu"}
    assert all(item["is_acknowledged"] is False for item in body["items"])


@pytest.mark.asyncio
async def test_empty_checklist_is_considered_fully_acknowledged(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    """Note không thiếu gì thì không được chặn ký."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    body = (await api.get(checklist_url(note.id), headers=await auth_headers(doctor))).json()

    assert body["items"] == []
    assert body["all_acknowledged"] is True


@pytest.mark.asyncio
async def test_acknowledging_one_item_leaves_the_others_pending(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    """Bác sĩ tick từng mục, không phải tick cả cụm."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    first = missing_field_factory(note)
    missing_field_factory(note)
    headers = await auth_headers(doctor)

    response = await api.post(acknowledge_url(note.id, first.id), headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["is_acknowledged"] is True

    body = (await api.get(checklist_url(note.id), headers=headers)).json()
    assert body["acknowledged_count"] == 1
    assert body["pending_count"] == 1
    assert body["all_acknowledged"] is False


@pytest.mark.asyncio
async def test_acknowledgement_records_who_checked_and_when(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    item = missing_field_factory(note)

    await api.post(acknowledge_url(note.id, item.id), headers=await auth_headers(doctor))

    db_session.refresh(item)
    assert item.acknowledged_by_user_id == doctor.id
    assert item.acknowledged_at is not None


@pytest.mark.asyncio
async def test_acknowledging_twice_is_harmless(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    item = missing_field_factory(note)
    headers = await auth_headers(doctor)

    first = await api.post(acknowledge_url(note.id, item.id), headers=headers)
    second = await api.post(acknowledge_url(note.id, item.id), headers=headers)

    assert second.status_code == 200, second.text
    # Lần bấm thứ hai không được ghi đè dấu thời gian của lần đầu.
    assert second.json()["acknowledged_at"] == first.json()["acknowledged_at"]


@pytest.mark.asyncio
async def test_unchecked_items_do_not_block_signing_after_review_attestation(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    """Checklist is informational; explicit content/ICD attestation controls signing."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    missing_field_factory(note)
    missing_field_factory(note)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_signing_succeeds_once_every_item_is_checked(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    first = missing_field_factory(note)
    second = missing_field_factory(note)
    headers = await auth_headers(doctor)

    await api.post(acknowledge_url(note.id, first.id), headers=headers)
    await api.post(acknowledge_url(note.id, second.id), headers=headers)
    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_signed_note_freezes_the_checklist(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    item = missing_field_factory(note)
    headers = await auth_headers(doctor)
    await api.post(acknowledge_url(note.id, item.id), headers=headers)
    await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    another = missing_field_factory(note)
    response = await api.post(acknowledge_url(note.id, another.id), headers=headers)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_item_of_another_note_is_not_reachable(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    own_note = note_factory(encounter, doctor)
    foreign = missing_field_factory(note_factory(encounter, doctor))

    response = await api.post(acknowledge_url(own_note.id, foreign.id), headers=await auth_headers(doctor))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_another_clinician_cannot_read_or_acknowledge(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)
    item = missing_field_factory(note)
    headers = await auth_headers(intruder)

    assert (await api.get(checklist_url(note.id), headers=headers)).status_code == 403
    assert (await api.post(acknowledge_url(note.id, item.id), headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_read_the_checklist(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    """`reason` trích từ transcript nên là PHI — admin không đọc."""
    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(doctor), doctor)
    missing_field_factory(note)

    response = await api.get(checklist_url(note.id), headers=await auth_headers(admin))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_checklist_routes_require_authentication(
    api, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    item = missing_field_factory(note)

    assert (await api.get(checklist_url(note.id))).status_code == 401
    assert (await api.post(acknowledge_url(note.id, item.id))).status_code == 401


@pytest.mark.asyncio
async def test_unknown_item_is_404(api, auth_headers, user_factory, encounter_factory, note_factory):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.post(acknowledge_url(note.id, uuid.uuid4()), headers=await auth_headers(doctor))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_severity_is_preserved_from_the_checker(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    missing_field_factory(note, severity=MissingFieldSeverity.WARNING)

    body = (await api.get(checklist_url(note.id), headers=await auth_headers(doctor))).json()

    assert body["items"][0]["severity"] == MissingFieldSeverity.WARNING.value
