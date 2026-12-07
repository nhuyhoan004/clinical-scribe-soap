from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.stt.realtime import gemini_live
from src.stt.realtime.vocabulary import build_medical_vocabulary


def test_dynamic_vocabulary_selects_matching_specialty_and_deduplicates_hints(tmp_path):
    path = tmp_path / "vocabulary.json"
    path.write_text(
        """{
          "common": ["SpO2", "paracetamol"],
          "categories": {
            "cardio": {
              "triggers": ["tim mạch"],
              "terms": ["rung nhĩ", "SpO2"]
            },
            "respiratory": {
              "triggers": ["hô hấp"],
              "terms": ["COPD"]
            }
          }
        }""",
        encoding="utf-8",
    )

    terms = build_medical_vocabulary(
        encounter_type="Khám Tim Mạch",
        hints=["  atorvastatin  ", "paracetamol", "atorvastatin"],
        path=str(path),
        max_terms=100,
    )

    assert terms == ("SpO2", "paracetamol", "rung nhĩ", "atorvastatin")
    assert "COPD" not in terms


def test_dynamic_vocabulary_sanitizes_and_caps_untrusted_hints(tmp_path):
    path = tmp_path / "vocabulary.json"
    path.write_text('{"common": ["A"], "categories": {}}', encoding="utf-8")

    terms = build_medical_vocabulary(
        hints=["B\u0000\n C", "D", "E"],
        path=str(path),
        max_terms=3,
    )

    assert terms == ("A", "B C", "D")


def test_specialty_trigger_matches_words_not_substrings(tmp_path):
    path = tmp_path / "vocabulary.json"
    path.write_text(
        '{"common": [], "categories": {"respiratory": {"triggers": ["ho"], "terms": ["COPD"]}}}',
        encoding="utf-8",
    )

    assert build_medical_vocabulary(encounter_type="Khám đa khoa", path=str(path)) == ()
    assert build_medical_vocabulary(encounter_type="Khám ho", path=str(path)) == ("COPD",)


@pytest.mark.asyncio
async def test_token_is_one_use_and_locked_to_verbatim_and_vocabulary(monkeypatch):
    captured: dict = {}

    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"name": "auth_tokens/ephemeral-test"}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, json):
            captured.update(url=url, headers=headers, json=json)
            return Response()

    settings = SimpleNamespace(
        gemini_api_key="server-secret",
        stt_realtime_token_lifetime_seconds=720,
        stt_realtime_new_session_seconds=120,
        stt_realtime_model="gemini-3.5-transcribe-live",
        stt_realtime_language="vi-VN",
        stt_realtime_api_base="https://generativelanguage.googleapis.com/v1beta",
        stt_realtime_token_timeout_seconds=10,
    )
    monkeypatch.setattr(gemini_live, "get_settings", lambda: settings)
    monkeypatch.setattr(gemini_live.httpx, "AsyncClient", lambda **_kwargs: Client())

    result = await gemini_live.GeminiLiveTokenIssuer().issue(vocabulary=("SpO2", "rung nhĩ"))

    assert result.token == "auth_tokens/ephemeral-test"
    assert result.expires_at > datetime.now(UTC)
    assert captured["headers"]["x-goog-api-key"] == "server-secret"
    config = captured["json"]["bidiGenerateContentSetup"]
    transcription = config["inputAudioTranscription"]
    assert captured["json"]["uses"] == 1
    assert config["generationConfig"]["responseModalities"] == ["TEXT"]
    assert transcription == {
        "languageCodes": ["vi-VN"],
        "customVocabulary": ["SpO2", "rung nhĩ"],
        "mode": "VERBATIM",
    }
