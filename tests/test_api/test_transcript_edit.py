"""Sửa chữ của một lượt thoại trong transcript.

Cố ý không có điều kiện nào chặn: bác sĩ nghe lại và sửa được bất cứ lúc nào.
Đổi lại, chỉ CHỮ được sửa — mốc thời gian, cụm người nói và vai giữ nguyên — và
mỗi lần sửa để lại một dòng audit.
"""

import uuid

import pytest

from src.models.database import AuditLog, Transcript, TranscriptSegment, TranscriptUtterance


def utterance_url(transcript_id: uuid.UUID, utterance_id: str) -> str:
    return f"/api/v1/transcripts/{transcript_id}/utterances/{utterance_id}"


@pytest.fixture
def recording_transcript(db_session):
    """Transcript kiểu ghi âm với hai lượt liên tiếp của hai vai khác nhau."""

    def create(encounter):
        transcript = Transcript(
            encounter_id=encounter.id,
            source="recording",
            raw_content="Bác sĩ: Anh thấy sao?\nBệnh nhân: Tôi ho nhiều.",
            content="Bác sĩ: Anh thấy sao?\nBệnh nhân: Tôi ho nhiều.",
            language="vi",
            processing_status="ready",
            speaker_mapping_status="suggested",
        )
        db_session.add(transcript)
        db_session.flush()
        for ordinal, (uid, role, text, start) in enumerate(
            [("utt-0000000", "doctor", "Anh thấy sao?", 0), ("utt-0000001", "patient", "Tôi ho nhiều.", 2000)]
        ):
            db_session.add(
                TranscriptUtterance(
                    transcript_id=transcript.id,
                    utterance_id=uid,
                    ordinal=ordinal,
                    text=text,
                    start_ms=start,
                    end_ms=start + 1500,
                    speaker_cluster_id="spk_0" if role == "doctor" else "spk_1",
                    role=role,
                    attribution_status="attributed",
                    first_word_ordinal=ordinal * 3,
                    last_word_ordinal=ordinal * 3 + 2,
                )
            )
            db_session.add(
                TranscriptSegment(
                    transcript_id=transcript.id,
                    provider_segment_id=uid,
                    ordinal=ordinal,
                    start_seconds=start / 1000,
                    end_seconds=(start + 1500) / 1000,
                    speaker_id="spk_0" if role == "doctor" else "spk_1",
                    text=text,
                )
            )
        db_session.commit()
        return transcript

    return create


@pytest.mark.asyncio
async def test_editing_a_line_rewrites_only_that_line(
    api, auth_headers, db_session, user_factory, encounter_factory, recording_transcript
):
    doctor = user_factory()
    transcript = recording_transcript(encounter_factory(doctor))

    response = await api.patch(
        utterance_url(transcript.id, "utt-0000001"),
        json={"text": "Tôi ho có đờm vàng năm ngày."},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text
    assert response.json()["text"] == "Tôi ho có đờm vàng năm ngày."

    db_session.expire_all()
    refreshed = db_session.get(Transcript, transcript.id)
    assert "Tôi ho có đờm vàng năm ngày." in refreshed.content
    # Lượt không bị sửa phải còn nguyên.
    assert "Anh thấy sao?" in refreshed.content
    assert "Tôi ho nhiều." not in refreshed.content


@pytest.mark.asyncio
async def test_editing_keeps_timing_speaker_and_role(
    api, auth_headers, db_session, user_factory, encounter_factory, recording_transcript
):
    """Sửa một từ nghe nhầm không được làm lệch đồng hồ audio hay đổi ai đã nói."""

    doctor = user_factory()
    transcript = recording_transcript(encounter_factory(doctor))

    await api.patch(
        utterance_url(transcript.id, "utt-0000001"),
        json={"text": "Chữ hoàn toàn khác"},
        headers=await auth_headers(doctor),
    )

    db_session.expire_all()
    utterance = db_session.query(TranscriptUtterance).filter_by(utterance_id="utt-0000001").one()
    assert (utterance.start_ms, utterance.end_ms) == (2000, 3500)
    assert utterance.speaker_cluster_id == "spk_1"
    assert utterance.role == "patient"


@pytest.mark.asyncio
async def test_segment_copy_stays_in_sync(
    api, auth_headers, db_session, user_factory, encounter_factory, recording_transcript
):
    """Để lệch thì hai màn hình cùng một lượt lại hiện hai nội dung khác nhau."""

    doctor = user_factory()
    transcript = recording_transcript(encounter_factory(doctor))

    await api.patch(
        utterance_url(transcript.id, "utt-0000000"),
        json={"text": "Hôm nay anh thấy trong người thế nào?"},
        headers=await auth_headers(doctor),
    )

    db_session.expire_all()
    segment = db_session.query(TranscriptSegment).filter_by(provider_segment_id="utt-0000000").one()
    assert segment.text == "Hôm nay anh thấy trong người thế nào?"


@pytest.mark.asyncio
async def test_editing_writes_a_phi_free_audit_row(
    api, auth_headers, db_session, user_factory, encounter_factory, recording_transcript
):
    doctor = user_factory()
    transcript = recording_transcript(encounter_factory(doctor))
    secret = "Nội dung không được vào audit"

    await api.patch(
        utterance_url(transcript.id, "utt-0000001"),
        json={"text": secret},
        headers=await auth_headers(doctor),
    )

    row = db_session.query(AuditLog).filter_by(action="transcript.edit", target_id=transcript.id).one()
    assert row.actor_user_id == doctor.id
    assert secret not in str(row.__dict__)


@pytest.mark.asyncio
async def test_editing_is_allowed_after_a_note_exists(
    api, auth_headers, user_factory, encounter_factory, note_factory, recording_transcript
):
    """Không chặn: bản đồ nguồn của note đọc từ snapshot v1 nên note đã có không đổi theo."""

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript = recording_transcript(encounter)
    note_factory(encounter, doctor)

    response = await api.patch(
        utterance_url(transcript.id, "utt-0000001"),
        json={"text": "Sửa sau khi đã có note"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_blank_text_and_unknown_utterance_are_rejected(
    api, auth_headers, user_factory, encounter_factory, recording_transcript
):
    doctor = user_factory()
    transcript = recording_transcript(encounter_factory(doctor))
    headers = await auth_headers(doctor)

    blank = await api.patch(utterance_url(transcript.id, "utt-0000001"), json={"text": "   "}, headers=headers)
    missing = await api.patch(utterance_url(transcript.id, "utt-9999999"), json={"text": "x"}, headers=headers)

    assert blank.status_code == 422, blank.text
    assert missing.status_code == 404, missing.text


@pytest.mark.asyncio
async def test_another_clinician_cannot_edit(api, auth_headers, user_factory, encounter_factory, recording_transcript):
    owner = user_factory()
    intruder = user_factory()
    transcript = recording_transcript(encounter_factory(owner))

    response = await api.patch(
        utterance_url(transcript.id, "utt-0000001"),
        json={"text": "Không được phép"},
        headers=await auth_headers(intruder),
    )

    assert response.status_code == 403, response.text
