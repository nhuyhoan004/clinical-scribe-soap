"""Ký duyệt: cảnh báo chứ không chặn (P0-1).

Không có điều kiện nào khoá được nút ký. Bác sĩ thấy cảnh báo liệt kê đúng
những gì chưa xác nhận, và nếu vẫn ký thì server ghi lại trung thực hiện trạng
đó: lời khai lưu vào phiên bản ký, mục còn lại tự đánh dấu đã kiểm trong cùng
transaction — đúng cách mã ICD chưa chọn được xử lý.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text

from src.models.database import Note, NoteStatus, NoteVersion

SIGN_PAYLOAD = {"reviewed_content": True, "reviewed_icd": True}


def sign_url(note_id: uuid.UUID) -> str:
    return f"/api/v1/notes/{note_id}/sign"


def checklist_url(note_id: uuid.UUID) -> str:
    return f"/api/v1/notes/{note_id}/checklist"


def signed_snapshot(db_session, note_id: uuid.UUID) -> dict:
    db_session.expire_all()
    version = db_session.scalar(
        select(NoteVersion).where(NoteVersion.note_id == note_id).order_by(NoteVersion.version_number.desc()).limit(1)
    )
    return version.content_snapshot


# ---- Không có gì chặn việc ký ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"reviewed_content": False, "reviewed_icd": True},
        {"reviewed_content": True, "reviewed_icd": False},
        {"reviewed_content": False, "reviewed_icd": False},
    ],
)
async def test_missing_attestation_does_not_block_signing(
    api, auth_headers, user_factory, encounter_factory, note_factory, payload
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.post(sign_url(note.id), json=payload, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_unhandled_items_do_not_block_signing(
    api, auth_headers, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    missing_field_factory(note)
    missing_field_factory(note)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text


# ---- Nhưng hiện trạng phải được ghi lại trung thực -------------------------


@pytest.mark.asyncio
async def test_signing_records_what_the_clinician_actually_attested(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    """Lời khai không còn chặn ký, nên nó phải để lại dấu vết trong phiên bản đã ký."""

    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.post(
        sign_url(note.id),
        json={"reviewed_content": True, "reviewed_icd": False},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text
    assert signed_snapshot(db_session, note.id)["attested"] == {
        "reviewed_content": True,
        "reviewed_icd": False,
    }


@pytest.mark.asyncio
async def test_outstanding_items_are_closed_and_named_in_the_signed_version(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, missing_field_factory
):
    """Không đóng thì checklist của một note đã ký vĩnh viễn nói 'còn N mục chưa xử lý'
    mà không còn đường nào tick — hồ sơ nói sai về chính nó."""

    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    missing_field_factory(note)
    missing_field_factory(note)
    headers = await auth_headers(doctor)

    await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    checklist = (await api.get(checklist_url(note.id), headers=headers)).json()
    assert checklist["pending_count"] == 0
    assert checklist["all_acknowledged"] is True
    assert len(signed_snapshot(db_session, note.id)["auto_acknowledged_fields"]) == 2


@pytest.mark.asyncio
async def test_items_the_clinician_already_handled_are_not_relisted(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, missing_field_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    item = missing_field_factory(note)
    headers = await auth_headers(doctor)

    await api.post(f"{checklist_url(note.id)}/{item.id}/acknowledge", headers=headers)
    await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert signed_snapshot(db_session, note.id)["auto_acknowledged_fields"] == []


# ---- Khoá dòng: ký hai lần vẫn chỉ ra một chữ ký ---------------------------


@pytest.mark.asyncio
async def test_signing_twice_returns_conflict_and_keeps_one_version(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    """Bấm ký hai lần (đúp chuột, hai tab) chỉ tạo một chữ ký."""

    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    first = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)
    second = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text

    db_session.expire_all()
    versions = db_session.query(NoteVersion).filter(NoteVersion.note_id == note.id).count()
    assert versions == 1, "Ký hai lần không được tạo hai phiên bản"


def test_locked_reread_sees_a_concurrent_commit(db_session, user_factory, encounter_factory, note_factory):
    """Câu `SELECT ... FOR UPDATE` của `sign_note` phải đọc lại dòng vừa khoá.

    Đây là tầng mà lỗi thật sự sống, và test qua HTTP KHÔNG bắt được nó: mỗi
    request có session riêng nên identity map không bao giờ cũ.

    Trong một request thì ngược lại — `get_accessible_note` đã nạp note vào
    session trước khi `sign_note` chạy. Thiếu `populate_existing`, SQLAlchemy
    trả lại đúng object đó mà không đọc thuộc tính từ dòng vừa khoá: khoá lấy
    được, nhưng `note.status` vẫn là giá trị đọc TRƯỚC khi chờ khoá, nên lần ký
    thứ hai vẫn lọt qua đúng chỗ dòng khoá sinh ra để chặn.
    """

    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    note_id = note.id

    loaded = db_session.get(Note, note_id)
    assert loaded.status == NoteStatus.DRAFT

    # Đổi dòng bằng SQL thô: ORM không hay biết, đúng như khi một request khác
    # vừa ký xong. Dùng UPDATE thay vì một session thứ hai vì fixture chạy trong
    # transaction bị rollback nên connection khác không thấy dữ liệu này.
    db_session.execute(
        text("UPDATE notes SET status = 'approved', signed_by_user_id = :who, signed_at = :when WHERE id = :id"),
        {"who": doctor.id, "when": datetime.now(UTC), "id": note_id},
    )

    stale = db_session.scalar(select(Note).where(Note.id == note_id).with_for_update())
    assert stale.status == NoteStatus.DRAFT, "Không có populate_existing thì đọc lại vẫn ra giá trị cũ"

    fresh = db_session.scalar(
        select(Note).where(Note.id == note_id).with_for_update().execution_options(populate_existing=True)
    )
    assert fresh.status == NoteStatus.APPROVED.value
