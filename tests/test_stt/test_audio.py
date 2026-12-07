import io
import uuid
import wave
from pathlib import Path

import pytest
import soundfile as sf

from src.stt.audio import ingest_uploaded_audio


def _stereo_wav(sample_rate: int = 8000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00\x00\x00" * sample_rate)
    return output.getvalue()


@pytest.mark.asyncio
async def test_ingest_creates_one_16khz_mono_canonical_clock(tmp_path: Path):
    payload = io.BytesIO(_stereo_wav())

    async def read(size: int) -> bytes:
        return payload.read(size)

    asset = await ingest_uploaded_audio(
        read,
        recording_id=uuid.uuid4(),
        encounter_id=uuid.uuid4(),
        filename="visit.wav",
        base=tmp_path,
    )
    info = sf.info(asset.canonical_pcm_path)

    assert info.samplerate == 16000
    assert info.channels == 1
    assert asset.duration_ms == 1000
    assert asset.original_path.is_file()
    assert len(asset.original_sha256) == len(asset.canonical_sha256) == 64
