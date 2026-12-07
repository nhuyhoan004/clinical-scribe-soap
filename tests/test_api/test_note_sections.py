"""Nhãn "Chưa ghi nhận" cho khối SOAP rỗng (BL-041)."""

import pytest

from src.services.soap_sections import UNRECORDED_LABEL


def note_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}"


def section(body: dict, key: str) -> dict:
    return next(item for item in body["sections"] if item["key"] == key)


@pytest.mark.asyncio
async def test_all_four_sections_are_returned_in_soap_order(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.get(note_url(note.id), headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    assert [item["key"] for item in response.json()["sections"]] == [
        "subjective",
        "objective",
        "assessment",
        "plan",
    ]


@pytest.mark.asyncio
async def test_empty_section_is_labelled_instead_of_left_blank(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    """`note_factory` chỉ điền `subjective`; ba khối còn lại phải mang nhãn."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    body = (await api.get(note_url(note.id), headers=await auth_headers(doctor))).json()

    subjective = section(body, "subjective")
    assert subjective["is_recorded"] is True
    assert subjective["placeholder"] is None

    objective = section(body, "objective")
    assert objective["is_recorded"] is False
    assert objective["placeholder"] == UNRECORDED_LABEL


@pytest.mark.asyncio
async def test_label_says_empty_is_not_the_same_as_normal(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    """Điểm an toàn của story: Objective trống không được đọc thành "khám bình thường"."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    body = (await api.get(note_url(note.id), headers=await auth_headers(doctor))).json()

    detail = section(body, "objective")["placeholder_detail"]
    assert "bình thường" in detail


@pytest.mark.asyncio
async def test_whitespace_only_section_counts_as_unrecorded(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    note.plan = "   \n  "
    db_session.commit()

    body = (await api.get(note_url(note.id), headers=await auth_headers(doctor))).json()

    plan = section(body, "plan")
    assert plan["is_recorded"] is False
    assert plan["placeholder"] == UNRECORDED_LABEL
    # Nội dung rỗng không được trả về nguyên văn khoảng trắng.
    assert plan["content"] is None


@pytest.mark.asyncio
async def test_unrecorded_count_matches_the_empty_sections(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    body = (await api.get(note_url(note.id), headers=await auth_headers(doctor))).json()

    assert body["unrecorded_count"] == 3


@pytest.mark.asyncio
async def test_labels_disappear_after_the_doctor_fills_a_section(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    patched = await api.patch(note_url(note.id), json={"objective": "Mạch 80, không sốt."}, headers=headers)

    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert section(body, "objective")["is_recorded"] is True
    assert section(body, "objective")["placeholder"] is None
    assert body["unrecorded_count"] == 2


@pytest.mark.asyncio
async def test_signed_note_still_carries_the_labels(api, auth_headers, user_factory, encounter_factory, note_factory):
    """Màn hình note đã ký (wireframe mục 4.5) vẫn phải phân biệt rỗng với bình thường."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    signed = await api.post(
        f"/api/v1/notes/{note.id}/sign",
        json={"reviewed_content": True, "reviewed_icd": True},
        headers=await auth_headers(doctor),
    )

    assert signed.status_code == 200, signed.text
    assert section(signed.json()["note"], "plan")["placeholder"] == UNRECORDED_LABEL
