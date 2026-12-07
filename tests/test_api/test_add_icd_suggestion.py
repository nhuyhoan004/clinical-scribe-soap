"""BL-023 — bác sĩ tự thêm mã ICD vào note: `POST /notes/{note_id}/icd-suggestions`.

Điểm quan trọng nhất trong file này là
`test_manually_added_code_survives_signing`: mã thêm tay phải ghi `accepted`
ngay lúc thêm, không thì `reject_pending_icd_suggestions()` sẽ âm thầm loại nó
khi ký — bác sĩ thêm mã xong, ký, mã biến mất mà không có gì báo.
"""

import pytest
from sqlalchemy import select

from src.api.icd_catalog import get_icd_catalog
from src.icd.index import ICDCatalogIndex
from src.main import app
from src.models.database import AuditAction, AuditLog
from tests.test_icd.test_catalog_browse import _index, _record, _write_catalog

SIGN_PAYLOAD = {"reviewed_content": True, "reviewed_icd": True}


def add_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/icd-suggestions"


def suggestions_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/icd-suggestions"


def sign_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/sign"


@pytest.fixture
def icd_catalog_override(tmp_path):
    catalog = _index(tmp_path)
    app.dependency_overrides[get_icd_catalog] = lambda: catalog
    yield catalog
    app.dependency_overrides.pop(get_icd_catalog, None)
    catalog.close()


@pytest.fixture
def mortality_only_catalog_override(tmp_path):
    """Catalog riêng chỉ cho test cờ tử vong — không đưa mã này vào `_CATALOG`
    dùng chung, vì nó sẽ làm lệch số đếm ở `test_catalog_browse.py`."""
    source = tmp_path / "catalog.jsonl"
    cache = tmp_path / "index.db"
    _write_catalog(
        source,
        [_record("U13.9", "U13.9", "Sử dụng mã U13.9 trong tình huống khẩn cấp", mortality_only=True)],
    )
    catalog = ICDCatalogIndex.ensure(source, cache)
    app.dependency_overrides[get_icd_catalog] = lambda: catalog
    yield catalog
    app.dependency_overrides.pop(get_icd_catalog, None)
    catalog.close()


@pytest.mark.asyncio
async def test_add_icd_suggestion_happy_path(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    response = await api.post(add_url(note.id), json={"code": "A00.0"}, headers=headers)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["code"] == "A00.0"
    assert body["status"] == "accepted"
    assert body["source"] == "clinician_added"
    assert body["retrieval_mode"] == "manual"
    assert body["reliability"] == "review_only"


@pytest.mark.asyncio
async def test_add_icd_suggestion_writes_audit_event(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    await api.post(add_url(note.id), json={"code": "A00.0"}, headers=headers)

    event = db_session.scalar(
        select(AuditLog).where(
            AuditLog.action == AuditAction.ADD_MANUAL_ICD.value,
            AuditLog.note_id == note.id,
        )
    )
    assert event is not None
    assert event.note_id == note.id
    assert event.actor_user_id == doctor.id


@pytest.mark.asyncio
async def test_add_icd_suggestion_duplicate_code_is_409(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)
    first = await api.post(add_url(note.id), json={"code": "A00.0"}, headers=headers)
    assert first.status_code == 201, first.text

    response = await api.post(add_url(note.id), json={"code": "A00.0"}, headers=headers)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_add_icd_suggestion_unknown_code_is_404(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    response = await api.post(add_url(note.id), json={"code": "Z99.9"}, headers=headers)

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_add_icd_suggestion_rejects_mortality_only_code(
    api, auth_headers, user_factory, encounter_factory, note_factory, mortality_only_catalog_override
):
    """Dự án chỉ khám bệnh nhân sống — mã chỉ dùng cho nguyên nhân tử vong
    (0,1% danh mục thật) bị chặn ở đường thêm tay."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    response = await api.post(add_url(note.id), json={"code": "U13.9"}, headers=headers)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_add_icd_suggestion_on_signed_note_is_409(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)
    signed = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)
    assert signed.status_code == 200, signed.text

    response = await api.post(add_url(note.id), json={"code": "A00.0"}, headers=headers)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_another_clinicians_note_is_not_reachable(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    owner = user_factory()
    other = user_factory()
    note = note_factory(encounter_factory(owner), owner)

    response = await api.post(add_url(note.id), json={"code": "A00.0"}, headers=await auth_headers(other))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_manually_added_code_survives_signing(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_catalog_override
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)
    added = await api.post(add_url(note.id), json={"code": "A00.0"}, headers=headers)
    assert added.status_code == 201, added.text
    suggestion_id = added.json()["id"]

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)
    assert response.status_code == 200, response.text

    check = await api.get(suggestions_url(note.id), headers=headers)
    item = next(i for i in check.json()["items"] if i["id"] == suggestion_id)
    assert item["status"] == "accepted"
