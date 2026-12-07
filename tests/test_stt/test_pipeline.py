import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.stt.alignment import attribute_provider_speakers
from src.stt.contracts import (
    AsrTranscript,
    AsrWord,
    AttributedUtterance,
    FinalizedAudioAsset,
    SpeakerRoleAssignment,
)
from src.stt.orchestrator import STTOrchestrator, _reconcile_two_party_roles
from src.stt.providers.gemini import _annotations, _parse_word_annotations, _provider_error_code


def _asset(tmp_path: Path) -> FinalizedAudioAsset:
    original = tmp_path / "original.wav"
    canonical = tmp_path / "canonical.wav"
    original.touch()
    canonical.touch()
    return FinalizedAudioAsset(
        recording_id=uuid.uuid4(),
        original_path=original,
        canonical_pcm_path=canonical,
        storage_uri="original.wav",
        canonical_storage_uri="canonical.wav",
        original_sha256="a" * 64,
        canonical_sha256="b" * 64,
        size_bytes=10,
        duration_ms=2000,
        sample_rate=16000,
        channels=1,
    )


def _words() -> tuple[AsrWord, ...]:
    return (
        AsrWord(word_id="w0", text="Chào", start_ms=0, end_ms=300, source_chunk_id="c0"),
        AsrWord(word_id="w1", text="anh.", start_ms=310, end_ms=600, source_chunk_id="c0"),
        AsrWord(word_id="w2", text="Tôi", start_ms=900, end_ms=1100, source_chunk_id="c0"),
        AsrWord(word_id="w3", text="đau.", start_ms=1110, end_ms=1500, source_chunk_id="c0"),
    )


def test_gemini_word_annotations_include_provider_speaker():
    annotations = [
        SimpleNamespace(
            type="word_info",
            text="đau",
            start_offset="1.25s",
            end_offset="1.7s",
            speaker="speaker_2",
        )
    ]
    interaction = SimpleNamespace(steps=[SimpleNamespace(content=[SimpleNamespace(annotations=annotations)])])
    words = _parse_word_annotations(_annotations(interaction), chunk_id="chunk-0", offset_ms=1000)

    assert (words[0].text, words[0].start_ms, words[0].end_ms, words[0].provider_speaker_id) == (
        "đau",
        2250,
        2700,
        "speaker_2",
    )


def test_gemini_word_annotations_are_read_from_raw_response_dict():
    interaction = {
        "steps": [
            {
                "content": [
                    {
                        "annotations": [
                            {
                                "type": "word_info",
                                "text": "đau",
                                "start_offset": "1.25s",
                                "end_offset": "1.7s",
                                "speaker": "spk:1",
                            }
                        ]
                    }
                ]
            }
        ]
    }

    words = _parse_word_annotations(_annotations(interaction), chunk_id="chunk-0", offset_ms=0)

    assert len(words) == 1
    assert words[0].provider_speaker_id == "spk:1"


def test_provider_speaker_labels_drive_word_attribution_and_spans():
    words = tuple(
        word.model_copy(update={"provider_speaker_id": speaker})
        for word, speaker in zip(_words(), ("speaker_7", "speaker_7", "speaker_3", "speaker_3"), strict=True)
    )

    attributed, spans = attribute_provider_speakers(words)

    assert [item.speaker_cluster_ids for item in attributed] == [
        ("spk_0",),
        ("spk_0",),
        ("spk_1",),
        ("spk_1",),
    ]
    assert [(span.start_ms, span.end_ms, span.speaker_cluster_id) for span in spans] == [
        (0, 600, "spk_0"),
        (900, 1500, "spk_1"),
    ]


def test_two_party_role_reconciliation_uses_question_answer_structure():
    assignments = (
        SpeakerRoleAssignment(speaker_cluster_id="spk_0", role="caregiver", source="llm"),
        SpeakerRoleAssignment(speaker_cluster_id="spk_1", role="patient", source="llm"),
    )
    utterances = (
        AttributedUtterance(
            utterance_id="u0",
            text="Anh trai bị bệnh gì nhỉ?",
            word_ids=("w0",),
            start_ms=0,
            end_ms=1000,
            speaker_cluster_id="spk_0",
            attribution_status="attributed",
        ),
        AttributedUtterance(
            utterance_id="u1",
            text="Tôi đang bị cảm cúm.",
            word_ids=("w1",),
            start_ms=1100,
            end_ms=2200,
            speaker_cluster_id="spk_1",
            attribution_status="attributed",
        ),
        AttributedUtterance(
            utterance_id="u2",
            text="Để xem thử nào.",
            word_ids=("w2",),
            start_ms=2300,
            end_ms=3000,
            speaker_cluster_id="spk_0",
            attribution_status="attributed",
        ),
    )

    result = _reconcile_two_party_roles(assignments, utterances)

    assert [(item.speaker_cluster_id, item.role, item.source) for item in result] == [
        ("spk_0", "doctor", "llm"),
        ("spk_1", "patient", "llm"),
    ]


def test_role_reconciliation_does_not_override_three_party_encounter():
    assignments = (
        SpeakerRoleAssignment(speaker_cluster_id="spk_0", role="caregiver", source="llm"),
        SpeakerRoleAssignment(speaker_cluster_id="spk_1", role="patient", source="llm"),
        SpeakerRoleAssignment(speaker_cluster_id="spk_2", role="doctor", source="llm"),
    )

    assert _reconcile_two_party_roles(assignments, ()) == assignments


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (SimpleNamespace(status_code=401), "provider_auth_failed"),
        (SimpleNamespace(status_code=404), "provider_model_not_found"),
        (SimpleNamespace(status_code=429), "provider_rate_limited"),
        (SimpleNamespace(status_code=400), "provider_invalid_request"),
        (RuntimeError("API_KEY_IP_ADDRESS_BLOCKED: IP address restriction"), "provider_ip_restricted"),
        (RuntimeError("API_KEY_INVALID"), "provider_auth_failed"),
        (RuntimeError("network"), "provider_failed"),
    ],
)
def test_gemini_provider_errors_are_actionable(error, expected):
    assert _provider_error_code(error) == expected


@pytest.mark.asyncio
async def test_orchestrator_produces_final_output_without_review_or_retry(tmp_path: Path):
    class UnavailableRoleGateway:
        async def structured(self, *_args, **_kwargs):
            raise ValueError("role classifier unavailable")

    class Transcriber:
        async def transcribe(self, audio):
            words = tuple(
                word.model_copy(update={"provider_speaker_id": speaker})
                for word, speaker in zip(_words(), ("speaker_1", "speaker_1", "speaker_2", "speaker_2"), strict=True)
            )
            return AsrTranscript(
                text="Chào anh. Tôi đau.",
                words=words,
                duration_ms=audio.duration_ms,
                provider="fake-gemini",
                model="gemini-3.5-transcribe",
            )

    result = await STTOrchestrator(
        transcriber=Transcriber(),
        speaker_gateway=UnavailableRoleGateway(),  # type: ignore[arg-type]
    ).run(_asset(tmp_path))

    assert result.asr_model == "gemini-3.5-transcribe"
    assert result.diarization_model == "gemini-3.5-transcribe:provider-speaker-diarization"
    assert len(result.words) == 4
    assert len(result.utterances) == 2
    assert {assignment.role for assignment in result.role_assignments} == {"unknown"}
    assert all(assignment.source == "fallback" for assignment in result.role_assignments)
