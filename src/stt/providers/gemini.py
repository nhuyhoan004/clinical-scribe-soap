"""Gemini 3.5 Transcribe file adapter with word provenance and no retries."""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
from pathlib import Path
from typing import Any

import httpx
import soundfile as sf

from src.config import get_settings
from src.stt.contracts import AsrTranscript, AsrWord, FinalizedAudioAsset

logger = logging.getLogger(__name__)
_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
_OFFSET = re.compile(r"^([0-9]+(?:\.[0-9]+)?)s$")
_NO_SPACE_BEFORE = re.compile(r"\s+([,.;:!?%)\]}])")
_NO_SPACE_AFTER = re.compile(r"([([{])\s+")


class GeminiTranscriptionError(RuntimeError):
    """Sanitized final-ASR failure; provider payload is intentionally omitted."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class GeminiFileTranscriber:
    provider = "gemini"

    def __init__(self, *, client: Any | None = None) -> None:
        self._client = client

    def _active_client(self) -> Any:
        if self._client is not None:
            return self._client
        from google import genai

        settings = get_settings()
        api_key = settings.gemini_api_key.strip()
        if not api_key:
            raise GeminiTranscriptionError("provider_not_configured")
        self._client = genai.Client(api_key=api_key)
        return self._client

    async def transcribe(self, audio: FinalizedAudioAsset) -> AsrTranscript:
        settings = get_settings()
        words: list[AsrWord] = []
        request_ids: list[str] = []
        output_parts: list[str] = []
        chunks = _split_wav(audio.canonical_pcm_path, settings.stt_chunk_minutes, settings.stt_chunk_overlap_ms)
        try:
            for index, (chunk_path, offset_ms) in enumerate(chunks):
                chunk_id = f"chunk-{index:04d}"
                text, annotations, request_id = await self._transcribe_chunk(chunk_path)
                output_parts.append(text)
                if request_id:
                    request_ids.append(request_id)
                parsed = _parse_word_annotations(annotations, chunk_id=chunk_id, offset_ms=offset_ms)
                words = _merge_overlap(words, parsed)
        except GeminiTranscriptionError:
            raise
        except Exception as error:
            logger.warning("Gemini STT failed: %s", type(error).__name__)
            raise GeminiTranscriptionError("provider_failed") from error
        finally:
            for chunk_path, _ in chunks:
                if chunk_path != audio.canonical_pcm_path:
                    chunk_path.unlink(missing_ok=True)

        if not words:
            raise GeminiTranscriptionError("missing_word_annotations")
        renumbered = tuple(word.model_copy(update={"word_id": f"w{index:07d}"}) for index, word in enumerate(words))
        if not any(word.provider_speaker_id for word in renumbered):
            raise GeminiTranscriptionError("missing_speaker_annotations")
        canonical_text = _join_tokens([word.text for word in renumbered])
        if not canonical_text:
            canonical_text = " ".join(part.strip() for part in output_parts if part.strip())
        return AsrTranscript(
            text=canonical_text,
            words=renumbered,
            duration_ms=audio.duration_ms,
            provider=self.provider,
            model=settings.stt_model,
            provider_request_ids=tuple(request_ids),
        )

    async def _transcribe_chunk(self, path: Path) -> tuple[str, list[object], str]:
        settings = get_settings()
        client = self._active_client()
        uploaded = None
        try:
            uploaded = await client.aio.files.upload(file=path, config={"mime_type": "audio/wav"})
            await _wait_until_active(client, uploaded, settings.stt_timeout_seconds)
            # google-genai 2.16 currently strips the new nested VERBATIM fields
            # from the outgoing Interactions request and drops annotations from
            # its parsed response. Keep Files API lifecycle in the official SDK,
            # but call the documented REST endpoint directly until the generated
            # SDK supports this schema without data loss.
            payload = {
                "model": settings.stt_model,
                "input": [
                    {
                        "type": "audio",
                        "uri": uploaded.uri,
                        "mime_type": uploaded.mime_type or "audio/wav",
                    }
                ],
                "generation_config": {
                    "transcription_config": {
                        "language_codes": [settings.stt_language],
                        "mode": {
                            "type": "verbatim",
                            "diarization_mode": "speaker",
                            "timestamp_granularities": ["word"],
                        },
                    }
                },
                "store": False,
            }
            async with httpx.AsyncClient(timeout=settings.stt_timeout_seconds) as transport:
                response = await transport.post(
                    _INTERACTIONS_URL,
                    headers={"x-goog-api-key": settings.gemini_api_key.strip()},
                    json=payload,
                )
                response.raise_for_status()
                interaction = response.json()
            annotations = _annotations(interaction)
            request_id = str(response.headers.get("x-request-id") or _field(interaction, "id", "") or "")
            return str(_field(interaction, "output_text", "") or ""), annotations, request_id
        except GeminiTranscriptionError:
            raise
        except TimeoutError as error:
            raise GeminiTranscriptionError("provider_timeout") from error
        except Exception as error:
            raise GeminiTranscriptionError(_provider_error_code(error)) from error
        finally:
            if uploaded is not None and getattr(uploaded, "name", None):
                try:
                    await client.aio.files.delete(name=uploaded.name)
                except Exception as cleanup_error:
                    logger.error("Gemini uploaded-file cleanup failed: %s", type(cleanup_error).__name__)


async def _wait_until_active(client: Any, uploaded: Any, timeout_seconds: float) -> None:
    state = _state_name(uploaded)
    if not state or state == "ACTIVE":
        return
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    current = uploaded
    while state == "PROCESSING" and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.5)
        current = await client.aio.files.get(name=current.name)
        state = _state_name(current)
    if state != "ACTIVE":
        raise GeminiTranscriptionError("provider_file_processing_failed")


def _provider_error_code(error: Exception) -> str:
    """Map provider failures without persisting provider payloads or secrets."""

    response = getattr(error, "response", None)
    status = (
        getattr(error, "status_code", None) or getattr(response, "status_code", None) or getattr(error, "code", None)
    )
    message = str(error).upper()
    # Google returns 403 both for an invalid credential and for an otherwise
    # valid key whose application/IP allowlist rejects this host. Keep these
    # operationally distinct: rotating a valid key will not fix an IP policy.
    if "API_KEY_IP_ADDRESS_BLOCKED" in message or "IP ADDRESS RESTRICTION" in message:
        return "provider_ip_restricted"
    if "API_KEY_INVALID" in message or status in {401, 403}:
        return "provider_auth_failed"
    if status == 404:
        return "provider_model_not_found"
    if status == 429:
        return "provider_rate_limited"
    if status == 400:
        return "provider_invalid_request"
    return "provider_failed"


def _state_name(value: object) -> str:
    state = getattr(value, "state", None)
    return str(getattr(state, "name", state) or "").upper()


def _annotations(interaction: object) -> list[object]:
    found: list[object] = []
    for step in _field(interaction, "steps", []) or []:
        for content in _field(step, "content", []) or []:
            for annotation in _field(content, "annotations", []) or []:
                kind = _field(annotation, "type")
                if kind == "word_info":
                    found.append(annotation)
    return found


def _parse_word_annotations(annotations: list[object], *, chunk_id: str, offset_ms: int) -> list[AsrWord]:
    words: list[AsrWord] = []
    for index, annotation in enumerate(annotations):
        text = str(_field(annotation, "text", "") or "").strip()
        start_ms = _offset_ms(_field(annotation, "start_offset")) + offset_ms
        end_ms = _offset_ms(_field(annotation, "end_offset")) + offset_ms
        if not text or end_ms <= start_ms:
            continue
        words.append(
            AsrWord(
                word_id=f"{chunk_id}-w{index:07d}",
                text=text,
                start_ms=start_ms,
                end_ms=end_ms,
                source_chunk_id=chunk_id,
                provider_word_id=str(_field(annotation, "id", "") or "") or None,
                provider_speaker_id=str(_field(annotation, "speaker", "") or "") or None,
            )
        )
    return words


def _merge_overlap(existing: list[AsrWord], incoming: list[AsrWord]) -> list[AsrWord]:
    if not existing:
        return incoming
    merged = list(existing)
    for word in incoming:
        duplicate = any(
            prior.text.casefold() == word.text.casefold()
            and abs(prior.start_ms - word.start_ms) <= 500
            and abs(prior.end_ms - word.end_ms) <= 500
            for prior in merged[-20:]
        )
        if not duplicate:
            merged.append(word)
    merged.sort(key=lambda item: (item.start_ms, item.end_ms, item.word_id))
    return merged


def _split_wav(path: Path, chunk_minutes: int, overlap_ms: int) -> list[tuple[Path, int]]:
    info = sf.info(path)
    chunk_frames = chunk_minutes * 60 * info.samplerate
    if info.frames <= chunk_frames:
        return [(path, 0)]
    overlap_frames = round(overlap_ms * info.samplerate / 1000)
    step = max(1, chunk_frames - overlap_frames)
    chunks: list[tuple[Path, int]] = []
    with sf.SoundFile(path) as source:
        start = 0
        while start < info.frames:
            source.seek(start)
            samples = source.read(min(chunk_frames, info.frames - start), dtype="float32", always_2d=True)
            handle = tempfile.NamedTemporaryFile(prefix="stt-", suffix=".wav", delete=False)
            handle.close()
            chunk_path = Path(handle.name)
            sf.write(chunk_path, samples, info.samplerate, subtype="PCM_16")
            chunks.append((chunk_path, round(start * 1000 / info.samplerate)))
            start += step
    return chunks


def _offset_ms(value: object) -> int:
    if value is None:
        return 0
    if hasattr(value, "total_seconds"):
        return round(float(value.total_seconds()) * 1000)
    text = str(value).strip()
    match = _OFFSET.match(text)
    if not match:
        return 0
    return round(float(match.group(1)) * 1000)


def _field(value: object, name: str, default: object = None) -> object:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _join_tokens(tokens: list[str]) -> str:
    text = " ".join(token.strip() for token in tokens if token.strip())
    text = _NO_SPACE_BEFORE.sub(r"\1", text)
    return _NO_SPACE_AFTER.sub(r"\1", text).strip()
