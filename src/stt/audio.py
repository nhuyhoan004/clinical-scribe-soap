"""Durable audio ingestion and one canonical 16 kHz mono clock."""

from __future__ import annotations

import hashlib
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path, PurePosixPath

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from src.config import get_settings
from src.services.transcript_uploads import (
    EmptyContentError,
    FileTooLargeError,
    MalformedFileError,
    StorageUnavailableError,
    UnsupportedFileTypeError,
    safe_original_filename,
    upload_dir,
)
from src.stt.contracts import FinalizedAudioAsset

AUDIO_EXTENSIONS: dict[str, str] = {
    ".mp3": "mp3",
    ".wav": "wav",
    ".m4a": "m4a",
    ".webm": "webm",
    ".mp4": "mp4",
    ".ogg": "ogg",
}
READ_CHUNK_BYTES = 1024 * 1024
CANONICAL_SAMPLE_RATE = 16000


def detect_audio_kind(filename: str | None) -> str:
    suffix = PurePosixPath(safe_original_filename(filename)).suffix.lower()
    kind = AUDIO_EXTENSIONS.get(suffix)
    if kind is None:
        allowed = ", ".join(sorted(AUDIO_EXTENSIONS))
        raise UnsupportedFileTypeError(
            f"Chỉ nhận tệp ghi âm {allowed}. Tệp gửi lên có phần mở rộng “{suffix or 'không rõ'}”."
        )
    return kind


def _safe_paths(base: Path, encounter_id: uuid.UUID, kind: str) -> tuple[Path, str, Path, str]:
    relative = PurePosixPath(str(encounter_id)) / f"{uuid.uuid4().hex}.{kind}"
    canonical_relative = PurePosixPath(str(encounter_id)) / f"{uuid.uuid4().hex}.canonical.wav"
    resolved_base = base.resolve()
    original = (resolved_base / relative).resolve()
    canonical = (resolved_base / canonical_relative).resolve()
    for candidate in (original, canonical):
        if resolved_base != candidate and resolved_base not in candidate.parents:
            raise StorageUnavailableError("Đường dẫn lưu trữ audio không hợp lệ.")
    return original, str(relative), canonical, str(canonical_relative)


async def ingest_uploaded_audio(
    read: Callable[[int], Awaitable[bytes]],
    *,
    recording_id: uuid.UUID,
    encounter_id: uuid.UUID,
    filename: str | None,
    base: Path | None = None,
) -> FinalizedAudioAsset:
    """Persist an upload before ASR, then derive the shared canonical PCM file."""

    settings = get_settings()
    kind = detect_audio_kind(filename)
    root = base or upload_dir()
    original, storage_uri, canonical, canonical_uri = _safe_paths(root, encounter_id, kind)
    digest = hashlib.sha256()
    total = 0
    try:
        original.parent.mkdir(parents=True, exist_ok=True)
        with original.open("xb") as handle:
            while True:
                chunk = await read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > settings.stt_max_upload_bytes:
                    raise FileTooLargeError(
                        f"Tệp vượt giới hạn {settings.stt_max_upload_bytes / (1024 * 1024):.0f} MB."
                    )
                digest.update(chunk)
                handle.write(chunk)
        if total == 0:
            raise EmptyContentError("Tệp rỗng.")
        _to_canonical_pcm(original, canonical)
        info = sf.info(canonical)
        duration_ms = round(info.frames * 1000 / info.samplerate)
        if duration_ms <= 0:
            raise MalformedFileError("Tệp ghi âm không chứa âm thanh đọc được.")
        if duration_ms > settings.stt_max_audio_minutes * 60_000:
            raise FileTooLargeError(f"Ghi âm vượt giới hạn {settings.stt_max_audio_minutes} phút.")
        canonical_sha256 = _sha256_file(canonical)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        _discard_partial(original, canonical)
        if isinstance(error, (FileTooLargeError, EmptyContentError, MalformedFileError)):
            raise
        raise StorageUnavailableError("Không thể lưu hoặc chuẩn hóa tệp ghi âm.") from error
    except Exception:
        _discard_partial(original, canonical)
        raise

    return FinalizedAudioAsset(
        recording_id=recording_id,
        original_path=original,
        canonical_pcm_path=canonical,
        storage_uri=storage_uri,
        canonical_storage_uri=canonical_uri,
        original_sha256=digest.hexdigest(),
        canonical_sha256=canonical_sha256,
        size_bytes=total,
        duration_ms=duration_ms,
        sample_rate=info.samplerate,
        channels=info.channels,
    )


def load_audio_asset(
    *,
    recording_id: uuid.UUID,
    storage_uri: str,
    canonical_storage_uri: str,
    checksum_sha256: str,
    canonical_checksum_sha256: str,
    size_bytes: int,
    duration_ms: int,
    base: Path | None = None,
) -> FinalizedAudioAsset:
    root = (base or upload_dir()).resolve()
    original = (root / storage_uri).resolve()
    canonical = (root / canonical_storage_uri).resolve()
    for candidate in (original, canonical):
        if root != candidate and root not in candidate.parents:
            raise StorageUnavailableError("Đường dẫn audio đã lưu không hợp lệ.")
        if not candidate.is_file():
            raise StorageUnavailableError("Không tìm thấy tệp audio đã lưu.")
    info = sf.info(canonical)
    return FinalizedAudioAsset(
        recording_id=recording_id,
        original_path=original,
        canonical_pcm_path=canonical,
        storage_uri=storage_uri,
        canonical_storage_uri=canonical_storage_uri,
        original_sha256=checksum_sha256,
        canonical_sha256=canonical_checksum_sha256,
        size_bytes=size_bytes,
        duration_ms=duration_ms,
        sample_rate=info.samplerate,
        channels=info.channels,
    )


def _to_canonical_pcm(source: Path, target: Path) -> None:
    """Prefer bundled FFmpeg for webm/m4a; use libsndfile as a safe fallback."""

    try:
        import imageio_ffmpeg

        executable = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        executable = ""

    if executable:
        completed = subprocess.run(
            [
                executable,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(CANONICAL_SAMPLE_RATE),
                "-c:a",
                "pcm_s16le",
                "-y",
                str(target),
            ],
            check=False,
            capture_output=True,
            timeout=180,
        )
        if completed.returncode == 0 and target.is_file():
            return

    try:
        samples, sample_rate = sf.read(source, dtype="float32", always_2d=True)
    except (OSError, RuntimeError) as error:
        raise MalformedFileError("Tệp ghi âm bị hỏng hoặc không giải mã được.") from error
    mono = np.mean(samples, axis=1)
    if sample_rate != CANONICAL_SAMPLE_RATE:
        divisor = np.gcd(sample_rate, CANONICAL_SAMPLE_RATE)
        mono = resample_poly(mono, CANONICAL_SAMPLE_RATE // divisor, sample_rate // divisor)
    sf.write(target, mono, CANONICAL_SAMPLE_RATE, subtype="PCM_16")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(READ_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _discard_partial(*paths: Path) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
