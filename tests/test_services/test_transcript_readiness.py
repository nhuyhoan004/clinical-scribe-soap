import pytest

from src.models.database import Transcript
from src.services.note_generation import transcript_is_ai_ready


@pytest.mark.parametrize("mapping_status", ["suggested", "confirmed"])
def test_canonical_recording_mapping_is_ai_ready(mapping_status: str):
    transcript = Transcript(
        source="recording",
        content="Bác sĩ: Chào anh.\nBệnh nhân: Tôi đau đầu.",
        processing_status="ready",
        speaker_mapping_status=mapping_status,
    )

    assert transcript_is_ai_ready(transcript) is True


@pytest.mark.parametrize("mapping_status", ["not_applicable", "needs_review"])
def test_recording_without_a_canonical_mapping_is_blocked_even_if_marked_ready(mapping_status: str):
    transcript = Transcript(
        source="recording",
        content="Người nói A: Chào anh.",
        processing_status="ready",
        speaker_mapping_status=mapping_status,
    )

    assert transcript_is_ai_ready(transcript) is False


def test_pending_transcript_is_never_ai_ready():
    transcript = Transcript(
        source="paste",
        content="Bệnh nhân: Tôi đau đầu.",
        processing_status="pending",
        speaker_mapping_status="not_applicable",
    )

    assert transcript_is_ai_ready(transcript) is False
