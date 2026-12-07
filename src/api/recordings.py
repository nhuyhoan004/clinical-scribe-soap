"""Recording ingestion, one-shot STT status, provenance and audio playback."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.deps import CurrentUser, DbSession, get_accessible_encounter, require_roles
from src.models.database import (
    Encounter,
    EncounterStatus,
    Recording,
    SttJob,
    Transcript,
    TranscriptSpeakerAssignment,
    TranscriptUtterance,
    TranscriptWord,
    User,
    UserRole,
)
from src.models.schemas import (
    RecordingTranscriptionResponse,
    RecordingUploadMetadata,
    RecordingUploadResponse,
    TranscriptUtteranceItem,
    TranscriptWordItem,
)
from src.services.recordings import enqueue_recording_transcription
from src.services.transcript_uploads import UploadRejectedError, upload_dir

router = APIRouter(tags=["recordings"])
ClinicianOnly = Depends(require_roles(UserRole.CLINICIAN))


def _require_open_encounter(encounter: Encounter) -> None:
    if encounter.status != EncounterStatus.OPEN.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Chỉ thêm được ghi âm vào ca khám đang mở")


def _owned_recording(session: Session, recording_id: uuid.UUID, user: User) -> Recording:
    recording = session.get(Recording, recording_id)
    if recording is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy bản ghi âm")
    encounter = session.get(Encounter, recording.encounter_id)
    if encounter is None or encounter.clinician_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Bản ghi âm thuộc ca khám của bác sĩ khác")
    return recording


@router.post(
    "/encounters/{encounter_id}/recordings",
    response_model=RecordingUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[ClinicianOnly],
    summary="Lưu ghi âm và xếp một job STT cuối",
)
async def upload_recording(
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    uploader: CurrentUser,
    session: DbSession,
    file: Annotated[UploadFile, File(description="Tệp .mp3/.wav/.m4a/.webm/.mp4/.ogg")],
) -> RecordingUploadResponse:
    _require_open_encounter(encounter)
    try:
        result = await enqueue_recording_transcription(
            session,
            encounter=encounter,
            uploader=uploader,
            filename=file.filename,
            declared_mime_type=file.content_type,
            read=file.read,
        )
    except UploadRejectedError as rejected:
        raise HTTPException(status_code=rejected.http_status, detail=rejected.detail) from rejected

    response = RecordingUploadResponse(
        recording_id=result.recording.id,
        job_id=result.job.id,
        encounter_id=result.recording.encounter_id,
        status="queued",
        recording=RecordingUploadMetadata.model_validate(result.recording),
    )
    session.commit()
    return response


@router.get(
    "/recordings/{recording_id}/transcription",
    response_model=RecordingTranscriptionResponse,
    dependencies=[ClinicianOnly],
)
def recording_transcription(
    recording_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
) -> RecordingTranscriptionResponse:
    recording = _owned_recording(session, recording_id, user)
    job = session.scalar(select(SttJob).where(SttJob.recording_id == recording.id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy job phiên âm")
    if job.status != "succeeded" or job.transcript_id is None:
        return RecordingTranscriptionResponse(
            recording_id=recording.id,
            job_id=job.id,
            status=job.status,
            error_code=job.error_code,
        )

    transcript = session.get(Transcript, job.transcript_id)
    if transcript is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job hoàn thành nhưng thiếu transcript")
    words = list(
        session.scalars(
            select(TranscriptWord).where(TranscriptWord.transcript_id == transcript.id).order_by(TranscriptWord.ordinal)
        ).all()
    )
    utterances = list(
        session.scalars(
            select(TranscriptUtterance)
            .where(TranscriptUtterance.transcript_id == transcript.id)
            .order_by(TranscriptUtterance.ordinal)
        ).all()
    )
    assignments = list(
        session.scalars(
            select(TranscriptSpeakerAssignment)
            .where(TranscriptSpeakerAssignment.transcript_id == transcript.id)
            .order_by(TranscriptSpeakerAssignment.speaker_id)
        ).all()
    )
    return RecordingTranscriptionResponse(
        recording_id=recording.id,
        job_id=job.id,
        status="succeeded",
        transcript_id=transcript.id,
        content=transcript.content,
        character_count=len(transcript.content),
        speaker_mapping={item.speaker_id: item.confirmed_role or item.suggested_role for item in assignments},
        words=[
            TranscriptWordItem(
                word_id=item.word_id,
                ordinal=item.ordinal,
                text=item.text,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                speaker_cluster_ids=item.speaker_cluster_ids,
                attribution_status=item.attribution_status,
            )
            for item in words
        ],
        utterances=[
            TranscriptUtteranceItem(
                utterance_id=item.utterance_id,
                ordinal=item.ordinal,
                text=item.text,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                speaker_cluster_id=item.speaker_cluster_id,
                role=item.role,
                attribution_status=item.attribution_status,
            )
            for item in utterances
        ],
    )


@router.get("/recordings/{recording_id}/audio", dependencies=[ClinicianOnly])
def recording_audio(recording_id: uuid.UUID, user: CurrentUser, session: DbSession) -> FileResponse:
    recording = _owned_recording(session, recording_id, user)
    if not recording.canonical_storage_uri:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bản ghi chưa có audio phát lại")
    root = upload_dir().resolve()
    path = (root / recording.canonical_storage_uri).resolve()
    if root != path and root not in path.parents:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Đường dẫn audio không hợp lệ")
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy audio phát lại")
    return FileResponse(Path(path), media_type="audio/wav", filename="recording.wav")
