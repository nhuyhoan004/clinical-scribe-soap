"""Đọc note đã lưu theo ca khám.

Đây là đường để giao diện mở lại bản nháp sau khi tải lại trang: client không giữ
`note_id` qua một lần F5, nên không có route này thì bản nháp coi như mất dù nó
vẫn nằm trong CSDL. Phải là GET — `POST /encounters/{id}/notes` cũng trả về bản
nháp cũ, nhưng với ca khám chưa có note thì nó chạy agent thật.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from src.models.database import NoteStatus, UserRole

pytestmark = pytest.mark.asyncio


async def test_owner_reads_saved_note_of_encounter(api, auth_headers, user_factory, encounter_factory, note_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    note = note_factory(encounter, clinician)

    response = await api.get(f"/api/v1/encounters/{encounter.id}/notes", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body] == [str(note.id)]
    # Đủ để dựng lại editor: 4 khối SOAP và trạng thái.
    assert body[0]["subjective"] == "Đau đầu 2 ngày."
    assert body[0]["status"] == "draft"
    assert body[0]["encounter_id"] == str(encounter.id)


async def test_encounter_without_note_returns_empty_list(api, auth_headers, user_factory, encounter_factory):
    """Danh sách rỗng, KHÔNG phải 404: ca khám có thật, chỉ là chưa sinh note."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.get(f"/api/v1/encounters/{encounter.id}/notes", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    assert response.json() == []


async def test_notes_are_returned_newest_first(
    api, auth_headers, user_factory, encounter_factory, note_factory, db_session
):
    """Giao diện lấy phần tử đầu, nên thứ tự là một phần hợp đồng của route."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    older = note_factory(encounter, clinician, status=NoteStatus.APPROVED, signer=clinician)
    newer = note_factory(encounter, clinician)
    # Hai note tạo trong cùng transaction mang cùng `created_at` (Postgres lấy
    # `now()` theo transaction), nên phải đẩy mốc thời gian ra xa để kiểm đúng
    # thứ tự chứ không kiểm nhầm cách phá thế bằng nhau.
    older.created_at = datetime.now(UTC) - timedelta(days=1)
    db_session.commit()

    response = await api.get(f"/api/v1/encounters/{encounter.id}/notes", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [str(newer.id), str(older.id)]


async def test_note_of_another_encounter_is_not_included(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    """Ràng buộc theo `encounter_id` — không kéo note của ca khám khác sang."""
    clinician = user_factory()
    mine = encounter_factory(clinician)
    other = encounter_factory(clinician)
    note_factory(other, clinician)

    response = await api.get(f"/api/v1/encounters/{mine.id}/notes", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    assert response.json() == []


async def test_other_clinician_cannot_read_notes_of_encounter(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    owner = user_factory()
    intruder = user_factory()
    encounter = encounter_factory(owner)
    note_factory(encounter, owner)

    response = await api.get(f"/api/v1/encounters/{encounter.id}/notes", headers=await auth_headers(intruder))

    assert response.status_code == 403, response.text


async def test_admin_cannot_read_notes_of_encounter(api, auth_headers, user_factory, encounter_factory, note_factory):
    """Nội dung SOAP là PHI. Admin qua được ca khám nhưng không được đọc note."""
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(clinician)
    note_factory(encounter, clinician)

    response = await api.get(f"/api/v1/encounters/{encounter.id}/notes", headers=await auth_headers(admin))

    assert response.status_code == 403, response.text


async def test_reading_notes_requires_authentication(api, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.get(f"/api/v1/encounters/{encounter.id}/notes")

    assert response.status_code == 401, response.text


async def test_unknown_encounter_is_404(api, auth_headers, user_factory):
    clinician = user_factory()

    response = await api.get(f"/api/v1/encounters/{uuid.uuid4()}/notes", headers=await auth_headers(clinician))

    assert response.status_code == 404, response.text
