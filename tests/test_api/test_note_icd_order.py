"""Thứ tự mã ICD trả về cho giao diện.

Đường đọc phải sắp theo `rank` — thứ hạng mà bước LLM xếp lại (`src/icd/rerank.py`)
quyết định — chứ KHÔNG theo `confidence`. `confidence` là điểm RRF của bộ tra, và
sau khi xếp lại thì nó không còn khớp thứ tự lâm sàng.

Lỗi thật đã gặp trên dữ liệu demo (ca viêm phổi mắc phải cộng đồng): bộ tra + bước
xếp lại đặt J18.1 (viêm phổi thùy) ở hạng 1, nhưng vì J67.8 và C34.3 có điểm RRF
cao hơn nên giao diện hiện **C34.3 — u ác tính thùy dưới phổi** phía trên chẩn đoán
đúng. Test này khoá đúng tình huống đó lại.
"""

import pytest

pytestmark = pytest.mark.asyncio


async def test_suggestions_follow_rank_not_confidence(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """Dựng lại đúng số liệu của ca viêm phổi: hạng 1 lại là mã có điểm THẤP nhất."""
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    correct = icd_suggestion_factory(note, rank=1, confidence=0.02942, description="Viêm phổi thùy")
    plausible = icd_suggestion_factory(note, rank=2, confidence=0.03126, description="Viêm phổi quá mẫn do bụi")
    dangerous = icd_suggestion_factory(note, rank=3, confidence=0.02944, description="U ác tính thùy dưới phổi")

    response = await api.get(f"/api/v1/notes/{note.id}/icd-suggestions", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    returned = [item["id"] for item in response.json()["items"]]
    assert returned == [str(correct.id), str(plausible.id), str(dangerous.id)]


async def test_rows_without_rank_fall_back_to_confidence(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """Dòng lưu trước revision 20260813_09 không có `rank` — vẫn xếp theo điểm như cũ."""
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    weaker = icd_suggestion_factory(note, rank=None, confidence=0.3)
    stronger = icd_suggestion_factory(note, rank=None, confidence=0.9)

    response = await api.get(f"/api/v1/notes/{note.id}/icd-suggestions", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    returned = [item["id"] for item in response.json()["items"]]
    assert returned == [str(stronger.id), str(weaker.id)]


async def test_ranked_rows_come_before_unranked(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """Có hạng thì lên trước, dù điểm thấp hơn hẳn dòng không hạng."""
    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)
    unranked = icd_suggestion_factory(note, rank=None, confidence=0.99)
    ranked = icd_suggestion_factory(note, rank=1, confidence=0.01)

    response = await api.get(f"/api/v1/notes/{note.id}/icd-suggestions", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    returned = [item["id"] for item in response.json()["items"]]
    assert returned == [str(ranked.id), str(unranked.id)]


async def test_rank_must_be_positive(db_session, user_factory, encounter_factory, note_factory, icd_suggestion_factory):
    """CHECK `rank_positive` — hạng 0 hay hạng âm là dữ liệu sai, không phải lựa chọn."""
    import sqlalchemy

    clinician = user_factory()
    note = note_factory(encounter_factory(clinician), clinician)

    with pytest.raises(sqlalchemy.exc.IntegrityError):
        icd_suggestion_factory(note, rank=0)
    db_session.rollback()
