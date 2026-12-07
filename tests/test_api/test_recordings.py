"""Recording API only ingests and queues; provider work belongs to the worker."""

import io
import uuid
import wave
from pathlib import Path

import pytest
from sqlalchemy import select

from src.models.database import EncounterStatus, Recording, SttJob, Transcript, UserRole

pytestmark = pytest.mark.asyncio


def _wav_bytes(*, seconds: float = 0.25, sample_rate: int = 16000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * round(seconds * sample_rate))
    return output.getvalue()


@pytest.fixture
def upload_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "recording-assets"
    monkeypatch.setattr("src.stt.audio.upload_dir", lambda: root)
    monkeypatch.setattr("src.api.recordings.upload_dir", lambda: root)
    return root


def upload_url(encounter_id: uuid.UUID | str) -> str:
    return f"/api/v1/encounters/{encounter_id}/recordings"


async def test_upload_persists_audio_and_returns_a_durable_queued_job(
    api, auth_headers, user_factory, encounter_factory, db_session, upload_root
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("buoi-kham.wav", _wav_bytes(), "audio/wav")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued"
    assert body["encounter_id"] == str(encounter.id)
    recording = db_session.get(Recording, uuid.UUID(body["recording_id"]))
    job = db_session.get(SttJob, uuid.UUID(body["job_id"]))
    assert recording is not None and job is not None
    assert recording.duration_ms == 250
    assert recording.canonical_checksum_sha256
    assert job.status == "queued" and job.attempt_count == 0 and job.transcript_id is None
    assert (upload_root / recording.storage_uri).is_file()
    assert (upload_root / recording.canonical_storage_uri).is_file()
    assert db_session.scalar(select(Transcript).where(Transcript.recording_id == recording.id)) is None

    status_response = await api.get(
        f"/api/v1/recordings/{recording.id}/transcription",
        headers=await auth_headers(clinician),
    )
    assert status_response.status_code == 200
    assert status_response.json() == {
        "recording_id": str(recording.id),
        "job_id": str(job.id),
        "status": "queued",
        "error_code": None,
        "transcript_id": None,
        "content": None,
        "character_count": 0,
        "speaker_mapping": {},
        "words": [],
        "utterances": [],
    }

    audio_response = await api.get(
        f"/api/v1/recordings/{recording.id}/audio",
        headers=await auth_headers(clinician),
    )
    assert audio_response.status_code == 200
    assert audio_response.content.startswith(b"RIFF")


async def test_invalid_extension_and_malformed_audio_are_rejected_before_queueing(
    api, auth_headers, user_factory, encounter_factory, db_session, upload_root
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    headers = await auth_headers(clinician)

    unsupported = await api.post(
        upload_url(encounter.id),
        files={"file": ("ghi-am.pdf", b"%PDF-1.4", "application/pdf")},
        headers=headers,
    )
    malformed = await api.post(
        upload_url(encounter.id),
        files={"file": ("ghi-am.wav", b"not-wave", "audio/wav")},
        headers=headers,
    )

    assert unsupported.status_code == 415
    assert malformed.status_code == 422
    assert db_session.scalar(select(Recording).where(Recording.encounter_id == encounter.id)) is None
    assert (
        db_session.scalar(
            select(SttJob)
            .join(Recording, Recording.id == SttJob.recording_id)
            .where(Recording.encounter_id == encounter.id)
        )
        is None
    )


async def test_closed_or_foreign_encounters_and_admin_are_rejected(
    api, auth_headers, user_factory, encounter_factory, db_session, upload_root
):
    owner = user_factory()
    other = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(owner)
    audio = {"file": ("buoi-kham.wav", _wav_bytes(), "audio/wav")}

    foreign = await api.post(upload_url(encounter.id), files=audio, headers=await auth_headers(other))
    forbidden_admin = await api.post(upload_url(encounter.id), files=audio, headers=await auth_headers(admin))
    encounter.status = EncounterStatus.CLOSED.value
    db_session.commit()
    closed = await api.post(upload_url(encounter.id), files=audio, headers=await auth_headers(owner))

    assert foreign.status_code == 403
    assert forbidden_admin.status_code == 403
    assert closed.status_code == 409
    assert db_session.scalar(select(Recording).where(Recording.encounter_id == encounter.id)) is None
