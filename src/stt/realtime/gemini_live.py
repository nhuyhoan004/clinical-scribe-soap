"""Gemini Live ephemeral-token broker; audio never traverses this backend."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from src.config import get_settings

VERBATIM_MODE = "VERBATIM"


class GeminiLiveTokenError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class IssuedLiveToken:
    token: str
    expires_at: datetime


class GeminiLiveTokenIssuer:
    """Create one-use tokens constrained to the exact transcription config."""

    async def issue(self, *, vocabulary: tuple[str, ...]) -> IssuedLiveToken:
        settings = get_settings()
        api_key = settings.gemini_api_key.strip()
        if not api_key:
            raise GeminiLiveTokenError("provider_not_configured")

        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=settings.stt_realtime_token_lifetime_seconds)
        new_session_expires_at = now + timedelta(seconds=settings.stt_realtime_new_session_seconds)
        model = _qualified_model(settings.stt_realtime_model)
        transcription_config = {
            "languageCodes": [settings.stt_realtime_language],
            "customVocabulary": list(vocabulary),
            # Deliberately not configurable: clinical preview must preserve
            # fillers, repetitions and self-corrections instead of SMART edits.
            "mode": VERBATIM_MODE,
        }
        payload = {
            "uses": 1,
            "expireTime": expires_at.isoformat().replace("+00:00", "Z"),
            "newSessionExpireTime": new_session_expires_at.isoformat().replace("+00:00", "Z"),
            # The v1beta AuthToken REST schema accepts the constrained Live
            # setup directly at this top-level field.
            "bidiGenerateContentSetup": {
                "model": model,
                "generationConfig": {"responseModalities": ["TEXT"]},
                "inputAudioTranscription": transcription_config,
            },
        }
        url = f"{settings.stt_realtime_api_base.rstrip('/')}/auth_tokens"
        try:
            async with httpx.AsyncClient(timeout=settings.stt_realtime_token_timeout_seconds) as client:
                response = await client.post(
                    url,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                )
        except httpx.TimeoutException as error:
            raise GeminiLiveTokenError("provider_timeout") from error
        except httpx.HTTPError as error:
            raise GeminiLiveTokenError("provider_unavailable") from error

        provider_error = response.text.upper()
        if response.status_code == 429:
            raise GeminiLiveTokenError("provider_rate_limited")
        if "API_KEY_IP_ADDRESS_BLOCKED" in provider_error or "IP ADDRESS RESTRICTION" in provider_error:
            raise GeminiLiveTokenError("provider_ip_restricted")
        if response.status_code in {401, 403}:
            raise GeminiLiveTokenError("provider_auth_failed")
        if response.status_code >= 400:
            raise GeminiLiveTokenError("provider_failed")
        try:
            token = str(response.json().get("name", "")).strip()
        except ValueError as error:
            raise GeminiLiveTokenError("provider_invalid_response") from error
        if not token:
            raise GeminiLiveTokenError("provider_invalid_response")
        return IssuedLiveToken(token=token, expires_at=expires_at)


def get_live_token_issuer() -> GeminiLiveTokenIssuer:
    return GeminiLiveTokenIssuer()


def _qualified_model(model: str) -> str:
    value = model.strip()
    return value if value.startswith("models/") else f"models/{value}"
