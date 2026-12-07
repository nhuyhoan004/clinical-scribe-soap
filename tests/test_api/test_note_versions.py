"""`GET /notes/{id}/versions` — lịch sử sửa của note (BL-050 mở rộng).

Hồ sơ y tế không xoá: mỗi lần `PATCH` nội dung phải để lại một bản snapshot của
nội dung TRƯỚC khi bị ghi đè, không chỉ lúc ký duyệt (BL-055) như trước đây.
Xem `src/services/note_review.py::snapshot_note`.
"""

import pytest

from src.models.database import UserRole

pytestmark = pytest.mark.asyncio


def versions_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/versions"


def content_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}"


async def test_patching_content_creates_a_version_with_the_prior_content(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    headers = await auth_headers(clinician)

    patched = await api.patch(content_url(note.id), json={"subjective": "Đau đầu 5 ngày."}, headers=headers)
    assert patched.status_code == 200, patched.text

    versions = await api.get(versions_url(note.id), headers=headers)

    assert versions.status_code == 200, versions.text
    rows = versions.json()
    assert len(rows) == 1
    # Bản snapshot mang nội dung CŨ (trước khi sửa), không phải nội dung vừa ghi.
    assert rows[0]["subjective"] == "Đau đầu 2 ngày."
    assert rows[0]["version_number"] == 1
    assert "subjective" in rows[0]["change_reason"]


async def test_multiple_edits_stack_versions_newest_first(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    headers = await auth_headers(clinician)

    await api.patch(content_url(note.id), json={"subjective": "Bản sửa 1"}, headers=headers)
    await api.patch(content_url(note.id), json={"subjective": "Bản sửa 2"}, headers=headers)

    versions = await api.get(versions_url(note.id), headers=headers)

    assert versions.status_code == 200, versions.text
    rows = versions.json()
    assert [row["version_number"] for row in rows] == [2, 1]
    # v2 chụp lại đúng "Bản sửa 1" (bản đang có ngay trước lần sửa thứ hai).
    assert rows[0]["subjective"] == "Bản sửa 1"
    assert rows[1]["subjective"] == "Đau đầu 2 ngày."


async def test_patch_with_no_actual_change_does_not_create_a_version(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    headers = await auth_headers(clinician)

    same = await api.patch(content_url(note.id), json={"subjective": "Đau đầu 2 ngày."}, headers=headers)
    assert same.status_code == 200, same.text

    versions = await api.get(versions_url(note.id), headers=headers)
    assert versions.json() == []


async def test_signing_also_appears_in_version_history(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    headers = await auth_headers(clinician)

    signed = await api.post(
        f"/api/v1/notes/{note.id}/sign",
        json={"reviewed_content": True, "reviewed_icd": True},
        headers=headers,
    )
    assert signed.status_code == 200, signed.text

    versions = await api.get(versions_url(note.id), headers=headers)
    rows = versions.json()
    assert len(rows) == 1
    assert rows[0]["change_reason"] == "Ký duyệt"
    assert rows[0]["status"] == "approved"


async def test_other_clinician_cannot_read_version_history(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)

    response = await api.get(versions_url(note.id), headers=await auth_headers(intruder))

    assert response.status_code == 403, response.text


async def test_admin_cannot_read_version_history(api, auth_headers, user_factory, encounter_factory, note_factory):
    owner = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(owner), owner)

    response = await api.get(versions_url(note.id), headers=await auth_headers(admin))

    assert response.status_code == 403, response.text


async def test_reading_version_history_requires_authentication(api, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    response = await api.get(versions_url(note.id))

    assert response.status_code == 401, response.text
