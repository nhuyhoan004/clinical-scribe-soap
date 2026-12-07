"""Ingest recording assets and enqueue the unified final STT pipeline."""

from __future__ import annotations

import math
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from src.config import get_settings
from src.models.database import Encounter, Recording, SttJob, User
from src.services.stt_jobs import create_stt_job
from src.services.transcript_uploads import safe_original_filename
from src.stt.audio import AUDIO_EXTENSIONS, detect_audio_kind, ingest_uploaded_audio

MAX_RECORDING_UPLOAD_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class QueuedRecordingResult:
    recording: Recording
    job: SttJob


async def enqueue_recording_transcription(
    session: Session,
    *,
    encounter: Encounter,
    uploader: User,
    filename: str | None,
    declared_mime_type: str | None,
    read: Callable[[int], Awaitable[bytes]],
    base: Path | None = None,
) -> QueuedRecordingResult:
    original_filename = safe_original_filename(filename)
    detect_audio_kind(original_filename)
    recording_id = uuid.uuid4()
    asset = await ingest_uploaded_audio(
        read,
        recording_id=recording_id,
        encounter_id=encounter.id,
        filename=original_filename,
        base=base,
    )
    recording = Recording(
        id=recording_id,
        encounter_id=encounter.id,
        uploaded_by_user_id=uploader.id,
        storage_uri=asset.storage_uri,
        canonical_storage_uri=asset.canonical_storage_uri,
        original_filename=original_filename,
        mime_type=declared_mime_type,
        duration_seconds=math.ceil(asset.duration_ms / 1000),
        duration_ms=asset.duration_ms,
        size_bytes=asset.size_bytes,
        checksum_sha256=asset.original_sha256,
        canonical_checksum_sha256=asset.canonical_sha256,
        transcription_model=get_settings().stt_model,
    )
    session.add(recording)
    session.flush()
    job = create_stt_job(session, recording=recording)
    return QueuedRecordingResult(recording=recording, job=job)


__all__ = [
    "AUDIO_EXTENSIONS",
    "MAX_RECORDING_UPLOAD_BYTES",
    "QueuedRecordingResult",
    "detect_audio_kind",
    "enqueue_recording_transcription",
]
