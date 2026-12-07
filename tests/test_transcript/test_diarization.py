import pytest

from src.transcript.diarization import (
    DiarizedSegment,
    DiarizedTranscription,
    SpeakerRoleClassificationOutput,
    classification_is_ready,
    render_diarized_transcript,
    validate_role_classification,
)
from src.transcript.speaker_roles import manual_review_result


def _transcription() -> DiarizedTranscription:
    return DiarizedTranscription(
        text="Anh đau ở đâu? Tôi đau đầu hai ngày.",
        duration_seconds=4.2,
        model="gemini-provider-speaker-diarization",
        segments=[
            DiarizedSegment(
                segment_id="seg-0",
                start_seconds=0,
                end_seconds=1.8,
                speaker_id="A",
                text="Anh đau ở đâu?",
            ),
            DiarizedSegment(
                segment_id="seg-1",
                start_seconds=2,
                end_seconds=4.2,
                speaker_id="B",
                text="Tôi đau đầu hai ngày.",
            ),
        ],
    )


def _classification() -> SpeakerRoleClassificationOutput:
    return SpeakerRoleClassificationOutput.model_validate(
        {
            "assignments": [
                {
                    "speaker_id": "A",
                    "role": "doctor",
                    "evidence_segment_ids": ["seg-0"],
                    "requires_review": False,
                },
                {
                    "speaker_id": "B",
                    "role": "patient",
                    "evidence_segment_ids": ["seg-1"],
                    "requires_review": False,
                },
            ]
        }
    )


def test_validates_and_renders_one_role_for_each_whole_speaker_cluster():
    transcription = _transcription()
    classification = _classification()

    mapping = validate_role_classification(transcription, classification)

    assert mapping == {"A": "doctor", "B": "patient"}
    assert classification_is_ready(classification) is True
    assert render_diarized_transcript(transcription, mapping, clinical_labels=True) == (
        "Bác sĩ: Anh đau ở đâu?\nBệnh nhân: Tôi đau đầu hai ngày."
    )


def test_rejects_evidence_borrowed_from_another_speaker():
    classification = _classification()
    classification.assignments[0].evidence_segment_ids = ["seg-1"]

    with pytest.raises(ValueError, match="evidence must belong"):
        validate_role_classification(_transcription(), classification)


def test_empty_evidence_never_becomes_ai_ready():
    classification = _classification()
    classification.assignments[0].evidence_segment_ids = []

    assert classification_is_ready(classification) is False


def test_classifier_degradation_keeps_all_speakers_for_manual_review():
    transcription = _transcription()

    result = manual_review_result(transcription)
    mapping = validate_role_classification(transcription, result.output)

    assert mapping == {"A": "unknown", "B": "unknown"}
    assert classification_is_ready(result.output) is False
    assert render_diarized_transcript(transcription, mapping, clinical_labels=False) == (
        "Người nói A: Anh đau ở đâu?\nNgười nói B: Tôi đau đầu hai ngày."
    )


def test_consecutive_segments_from_the_same_speaker_form_one_clean_turn():
    transcription = _transcription().model_copy(
        update={
            "segments": (
                DiarizedSegment(
                    segment_id="seg-0",
                    start_seconds=0,
                    end_seconds=1,
                    speaker_id="A",
                    text="Anh đau ở đâu?",
                ),
                DiarizedSegment(
                    segment_id="seg-0b",
                    start_seconds=1,
                    end_seconds=1.8,
                    speaker_id="A",
                    text="Đau bao lâu rồi?",
                ),
                _transcription().segments[1],
            )
        }
    )

    assert (
        render_diarized_transcript(
            transcription,
            {"A": "doctor", "B": "patient"},
            clinical_labels=True,
        )
        == "Bác sĩ: Anh đau ở đâu? Đau bao lâu rồi?\nBệnh nhân: Tôi đau đầu hai ngày."
    )
