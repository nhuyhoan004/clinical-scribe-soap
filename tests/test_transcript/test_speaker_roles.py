import json
from types import SimpleNamespace

import pytest

from src.llm.request import LLMRequest
from src.transcript import speaker_roles
from src.transcript.diarization import (
    DiarizedSegment,
    DiarizedTranscription,
    SpeakerRoleClassificationOutput,
)
from src.transcript.speaker_roles import (
    SpeakerRoleClassificationError,
    _select_role_segments,
    classify_speaker_roles,
)


def _transcription() -> DiarizedTranscription:
    return DiarizedTranscription(
        text="Chào chị. Tôi ho ba ngày.",
        duration_seconds=3,
        model="gemini-provider-speaker-diarization",
        segments=[
            DiarizedSegment(
                segment_id="s0",
                start_seconds=0,
                end_seconds=1,
                speaker_id="A",
                text="Chào chị.",
            ),
            DiarizedSegment(
                segment_id="s1",
                start_seconds=1.2,
                end_seconds=3,
                speaker_id="B",
                text="Tôi ho ba ngày.",
            ),
        ],
    )


class CapturingGateway:
    provider = SimpleNamespace(model="role-model")

    def __init__(self, output: SpeakerRoleClassificationOutput):
        self.output = output
        self.request: LLMRequest | None = None

    async def structured(self, request: LLMRequest, output_schema):
        self.request = request
        assert output_schema is SpeakerRoleClassificationOutput
        return self.output


def _valid_output() -> SpeakerRoleClassificationOutput:
    return SpeakerRoleClassificationOutput.model_validate(
        {
            "assignments": [
                {
                    "speaker_id": "A",
                    "role": "doctor",
                    "evidence_segment_ids": ["s0"],
                    "requires_review": False,
                },
                {
                    "speaker_id": "B",
                    "role": "patient",
                    "evidence_segment_ids": ["s1"],
                    "requires_review": False,
                },
            ]
        }
    )


@pytest.fixture(autouse=True)
def _clear_classifier_caches():
    speaker_roles._default_gateway.cache_clear()
    yield
    speaker_roles._default_gateway.cache_clear()


@pytest.mark.asyncio
async def test_classifier_keeps_transcript_in_untrusted_user_content():
    gateway = CapturingGateway(_valid_output())

    result = await classify_speaker_roles(
        _transcription(),
        gateway=gateway,  # type: ignore[arg-type]
        safety_identifier="usr_test",
    )

    assert result.model == "role-model"
    assert gateway.request is not None
    assert gateway.request.stage == "stt_speaker_roles"
    assert gateway.request.safety_identifier == "usr_test"
    assert "Tôi ho ba ngày" not in gateway.request.instructions
    payload = json.loads(gateway.request.user_content)
    assert payload["speaker_ids"] == ["A", "B"]
    assert payload["segments"][1] == {
        "segment_id": "s1",
        "speaker_id": "B",
        "text": "Tôi ho ba ngày.",
    }


@pytest.mark.asyncio
async def test_classifier_selects_balanced_informative_segments_for_long_audio():
    segments = [
        DiarizedSegment(
            segment_id=f"s{index}",
            start_seconds=float(index),
            end_seconds=float(index + 1),
            speaker_id="A" if index % 2 == 0 else "B",
            text=(
                "Tôi bị đau ngực ba ngày nay."
                if index == 40
                else "Đánh giá và kế hoạch điều trị hiện tại."
                if index == 41
                else f"Nội dung đầy đủ {index}"
            ),
        )
        for index in range(80)
    ]
    transcription = DiarizedTranscription(
        text=" ".join(segment.text for segment in segments),
        duration_seconds=80,
        model="gemini-provider-speaker-diarization",
        segments=segments,
    )
    gateway = CapturingGateway(_valid_output())

    result = await classify_speaker_roles(transcription, gateway=gateway)  # type: ignore[arg-type]

    assert gateway.request is not None
    payload = json.loads(gateway.request.user_content)
    selected_ids = {item["segment_id"] for item in payload["segments"]}
    assert len(payload["segments"]) == 30
    assert {item["speaker_id"] for item in payload["segments"]} == {"A", "B"}
    assert {"s0", "s1", "s40", "s41", "s78", "s79"}.issubset(selected_ids)
    assert sum(len(item["text"]) for item in payload["segments"]) <= 12000
    assert all(len(item.evidence_segment_ids) < 40 for item in result.output.assignments)
    assert {
        item for assignment in result.output.assignments for item in assignment.evidence_segment_ids
    } == selected_ids


def test_role_segment_selection_honors_character_budget_and_keeps_each_speaker():
    segments = [
        DiarizedSegment(
            segment_id=f"s{index}",
            start_seconds=float(index),
            end_seconds=float(index + 1),
            speaker_id="A" if index % 2 == 0 else "B",
            text=("Nội dung lâm sàng " * 30) + str(index),
        )
        for index in range(20)
    ]
    transcription = DiarizedTranscription(
        text=" ".join(item.text for item in segments),
        duration_seconds=20,
        model="gemini-provider-speaker-diarization",
        segments=segments,
    )

    selected = _select_role_segments(transcription, max_segments=30, max_chars=2000)

    assert {item.speaker_id for item in selected} == {"A", "B"}
    assert sum(len(item.text) for item in selected) <= 2000
    source_ids = {item.segment_id for item in segments}
    assert all(item.segment_id in source_ids for item in selected)


def test_default_classifier_uses_common_llm_credentials_without_retries_or_fallback(monkeypatch):
    calls: list[dict[str, object]] = []
    provider = SimpleNamespace(model="role-model")

    def _provider_factory(**kwargs):
        calls.append(kwargs)
        return provider

    class FakeGateway:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(
        speaker_roles,
        "get_settings",
        lambda: SimpleNamespace(
            speaker_classifier_model="gpt-4o-mini",
            speaker_classifier_timeout_seconds=30,
        ),
    )
    monkeypatch.setattr(speaker_roles, "get_llm_provider", _provider_factory)
    monkeypatch.setattr(speaker_roles, "LLMGateway", FakeGateway)

    first = speaker_roles._default_gateway()
    second = speaker_roles._default_gateway()

    assert first is second
    assert calls == [{"model": "gpt-4o-mini"}]
    assert first.kwargs == {
        "provider": provider,
        "retries": 0,
        "timeout_seconds": 30,
        "allow_fallback_provider": False,
    }


@pytest.mark.asyncio
async def test_classifier_rejects_an_incomplete_speaker_set():
    incomplete = SpeakerRoleClassificationOutput.model_validate(
        {
            "assignments": [
                {
                    "speaker_id": "A",
                    "role": "doctor",
                    "evidence_segment_ids": ["s0"],
                    "requires_review": False,
                }
            ]
        }
    )

    with pytest.raises(SpeakerRoleClassificationError):
        await classify_speaker_roles(
            _transcription(),
            gateway=CapturingGateway(incomplete),  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_classifier_replaces_llm_copied_evidence_with_code_owned_ids():
    output = SpeakerRoleClassificationOutput.model_validate(
        {
            "assignments": [
                {
                    "speaker_id": "A",
                    "role": "doctor",
                    "evidence_segment_ids": ["mistyped-segment"],
                    "requires_review": False,
                },
                {
                    "speaker_id": "B",
                    "role": "patient",
                    "evidence_segment_ids": ["s0"],
                    "requires_review": False,
                },
            ]
        }
    )

    result = await classify_speaker_roles(
        _transcription(),
        gateway=CapturingGateway(output),  # type: ignore[arg-type]
    )

    assert [item.evidence_segment_ids for item in result.output.assignments] == [["s0"], ["s1"]]
