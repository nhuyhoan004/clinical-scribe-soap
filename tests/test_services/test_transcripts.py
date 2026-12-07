"""Lưu transcript đã dán (BL-011)."""

import uuid

import pytest

from src.services import transcripts as transcript_service
from src.services.transcripts import create_pasted_transcript


def test_normalization_failure_still_saves_what_the_doctor_typed(
    db_session, user_factory, encounter_factory, monkeypatch
):
    encounter = encounter_factory(user_factory())

    def broken_normalizer(_text: str):
        raise ValueError("config chuẩn hoá hỏng")

    monkeypatch.setattr(transcript_service, "normalize_transcript", broken_normalizer)
    transcript = create_pasted_transcript(db_session, encounter_id=encounter.id, raw_content="BS: xin chào.")

    assert transcript.processing_status == "failed"
    assert transcript.raw_content == "BS: xin chào."
    # `content` NOT NULL nên phải có gì đó; giữ bản thô để tính lại được sau.
    assert transcript.content == "BS: xin chào."


def test_successful_paste_is_ready_and_normalized(db_session, user_factory, encounter_factory):
    encounter = encounter_factory(user_factory())

    transcript = create_pasted_transcript(
        db_session, encounter_id=encounter.id, raw_content="BS: huyết áp 120/80 mm hg."
    )

    assert transcript.processing_status == "ready"
    assert "120/80 mmHg" in transcript.content
    assert transcript.raw_content == "BS: huyết áp 120/80 mm hg."


def test_transcript_belongs_to_the_encounter_it_was_pasted_into(db_session, user_factory, encounter_factory):
    encounter = encounter_factory(user_factory())

    transcript = create_pasted_transcript(db_session, encounter_id=encounter.id, raw_content="BS: xin chào.")

    assert transcript.encounter_id == encounter.id
    assert isinstance(transcript.id, uuid.UUID)


@pytest.mark.parametrize("raw", ["BS: một dòng.", "BS: dòng 1.\nBN: dòng 2."])
def test_raw_content_is_never_altered(db_session, user_factory, encounter_factory, raw):
    encounter = encounter_factory(user_factory())

    transcript = create_pasted_transcript(db_session, encounter_id=encounter.id, raw_content=raw)

    assert transcript.raw_content == raw
