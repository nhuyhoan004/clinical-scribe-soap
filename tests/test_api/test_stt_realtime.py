from datetime import UTC, datetime, timedelta

import pytest

from src.main import app
from src.stt.realtime.gemini_live import IssuedLiveToken, get_live_token_issuer

pytestmark = pytest.mark.asyncio


class FakeIssuer:
    def __init__(self):
        self.vocabulary: tuple[str, ...] = ()

    async def issue(self, *, vocabulary: tuple[str, ...]) -> IssuedLiveToken:
        self.vocabulary = vocabulary
        return IssuedLiveToken(
            token="auth_tokens/test-only",
            expires_at=datetime.now(UTC) + timedelta(minutes=12),
        )


async def test_clinician_gets_verbatim_session_with_dynamic_vocabulary(
    api, auth_headers, user_factory, encounter_factory
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    encounter.encounter_type = "Khám tim mạch"
    fake = FakeIssuer()
    app.dependency_overrides[get_live_token_issuer] = lambda: fake
    try:
        response = await api.post(
            "/api/v1/stt/realtime/session",
            json={"encounter_id": str(encounter.id), "medical_hints": ["atorvastatin"]},
            headers=await auth_headers(clinician),
        )
    finally:
        app.dependency_overrides.pop(get_live_token_issuer, None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "VERBATIM"
    assert body["model"] == "models/gemini-3.5-transcribe-live"
    assert body["audio_mime_type"] == "audio/pcm;rate=16000"
    assert "rung nhĩ" in body["custom_vocabulary"]
    assert "atorvastatin" in fake.vocabulary


async def test_clinician_cannot_provision_session_for_another_clinicians_encounter(
    api, auth_headers, user_factory, encounter_factory
):
    owner = user_factory()
    other = user_factory()
    encounter = encounter_factory(owner)
    fake = FakeIssuer()
    app.dependency_overrides[get_live_token_issuer] = lambda: fake
    try:
        response = await api.post(
            "/api/v1/stt/realtime/session",
            json={"encounter_id": str(encounter.id)},
            headers=await auth_headers(other),
        )
    finally:
        app.dependency_overrides.pop(get_live_token_issuer, None)

    assert response.status_code == 403
    assert fake.vocabulary == ()
