"""API banner bản nháp (BL-043)."""

import uuid

import pytest

from src.models.database import NoteStatus, UserRole

pytestmark = pytest.mark.asyncio


async def test_draft_note_banner_tells_the_doctor_to_review(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    note = note_factory(encounter, clinician)

    response = await api.get(f"/api/v1/notes/{note.id}/banner", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "draft"
    assert body["label"] == "BẢN NHÁP"
    assert body["requires_review"] is True
    assert body["dismissible"] is False
    assert body["signed_by_display_name"] is None


async def test_signed_note_banner_names_the_signer(api, auth_headers, user_factory, encounter_factory, note_factory):
    clinician = user_factory(display_name="BS. Minh")
    encounter = encounter_factory(clinician)
    note = note_factory(encounter, clinician, status=NoteStatus.APPROVED, signer=clinician)

    response = await api.get(f"/api/v1/notes/{note.id}/banner", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "approved"
    assert body["label"] == "ĐÃ KÝ"
    assert body["requires_review"] is False
    assert body["signed_by_display_name"] == "BS. Minh"
    assert body["signed_at"] is not None


async def test_banner_carries_no_note_content(api, auth_headers, user_factory, encounter_factory, note_factory):
    """Banner chỉ là metadata trạng thái, không rò nội dung bệnh án."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    note = note_factory(encounter, clinician)

    response = await api.get(f"/api/v1/notes/{note.id}/banner", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    assert "Đau đầu" not in response.text
    assert set(response.json()) == {
        "state",
        "label",
        "headline",
        "detail",
        "severity",
        "requires_review",
        "dismissible",
        "signed_at",
        "signed_by_display_name",
    }


async def test_other_clinician_cannot_read_the_banner(api, auth_headers, user_factory, encounter_factory, note_factory):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)

    response = await api.get(f"/api/v1/notes/{note.id}/banner", headers=await auth_headers(intruder))

    assert response.status_code == 403, response.text


async def test_admin_cannot_read_the_banner(api, auth_headers, user_factory, encounter_factory, note_factory):
    """Admin tra audit metadata, không mở bệnh án (ui-flow-wireframe mục 6)."""
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.get(f"/api/v1/notes/{note.id}/banner", headers=await auth_headers(admin))

    assert response.status_code == 403, response.text


async def test_unknown_note_is_404(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.get(f"/api/v1/notes/{uuid.uuid4()}/banner", headers=await auth_headers(clinician))

    assert response.status_code == 404, response.text


async def test_banner_requires_authentication(api, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.get(f"/api/v1/notes/{note.id}/banner")

    assert response.status_code == 401, response.text


async def test_disclaimer_catalogue_serves_both_templates(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.get("/api/v1/notes/disclaimer", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["draft"]["label"] == "BẢN NHÁP"
    assert body["draft"]["dismissible"] is False
    assert body["approved"]["label"] == "ĐÃ KÝ"
    assert body["approved"]["signed_by_display_name"] is None


async def test_disclaimer_catalogue_requires_authentication(api):
    response = await api.get("/api/v1/notes/disclaimer")

    assert response.status_code == 401, response.text
