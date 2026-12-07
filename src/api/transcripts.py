"""Nhập/dán transcript vào ca khám (BL-011) và tải lên dưới dạng tệp (BL-012)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.deps import (
    CurrentUser,
    DbSession,
    get_accessible_encounter,
    get_accessible_transcript,
    require_roles,
)
from src.models.database import AuditAction, Encounter, EncounterStatus, Transcript, TranscriptUpload, UserRole
from src.models.schemas import (
    CreateTranscriptRequest,
    SpeakerMappingResponse,
    TranscriptDiarizationView,
    TranscriptResponse,
    TranscriptSummary,
    TranscriptUploadMetadata,
    TranscriptUploadResponse,
    TranscriptUtteranceItem,
    UpdateSpeakerMappingRequest,
    UpdateUtteranceTextRequest,
)
from src.services.audit import append_audit_log, client_ip_address
from src.services.transcript_speakers import (
    SpeakerMappingConflictError,
    SpeakerMappingError,
    build_diarization_view,
    confirm_transcript_speaker_mapping,
)
from src.services.transcript_uploads import (
    SUPPORTED_EXTENSIONS,
    UploadRejectedError,
    create_uploaded_transcript,
    read_within_limit,
)
from src.services.transcripts import RECORDING_SOURCE, create_pasted_transcript, update_utterance_text

router = APIRouter(tags=["transcripts"])

# `require_roles(CLINICIAN)` chạy trước `get_accessible_encounter` nên nhánh cho
# admin trong dependency đó không bao giờ tới — admin không có quyền nào trên
# `transcripts` (database_guide.md mục 4).
ClinicianOnly = Depends(require_roles(UserRole.CLINICIAN))


def _require_open_encounter(encounter: Encounter) -> None:
    if encounter.status != EncounterStatus.OPEN.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chỉ thêm được transcript vào ca khám đang mở",
        )


@router.post(
    "/encounters/{encounter_id}/transcripts",
    response_model=TranscriptResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[ClinicianOnly],
)
def create_transcript(
    payload: CreateTranscriptRequest,
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    session: DbSession,
) -> Transcript:
    """Dán transcript vào ca khám của chính mình."""
    _require_open_encounter(encounter)
    # Pydantic đã chặn chuỗi rỗng, nhưng chuỗi toàn khoảng trắng thì lọt.
    if not payload.raw_content.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Transcript không được để trống",
        )

    transcript = create_pasted_transcript(session, encounter_id=encounter.id, raw_content=payload.raw_content)
    session.commit()
    session.refresh(transcript)
    return transcript


@router.post(
    "/encounters/{encounter_id}/transcripts/upload",
    response_model=TranscriptUploadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[ClinicianOnly],
    summary="Tải tệp transcript (.txt, .md, .docx) vào ca khám",
)
async def upload_transcript(
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    uploader: CurrentUser,
    session: DbSession,
    file: Annotated[UploadFile, File(description="Tệp .txt, .md hoặc .docx, tối đa 5 MB")],
) -> TranscriptUploadResponse:
    """Trích chữ từ tệp, lưu thành transcript và giữ lại bản gốc để đối chiếu.

    KHÔNG chạy agent: nội dung trả về để bác sĩ rà soát trước
    (`review_status = "pending_review"`).

    Quyền giống hệt đường dán tay: chỉ bác sĩ phụ trách ca khám. Admin bị
    `require_roles(CLINICIAN)` chặn từ trước — `transcripts` là `—` với admin trong
    bảng phân quyền, và tên tệp có thể chứa tên bệnh nhân.

    Ghi âm (.mp3/.wav/...) đi qua endpoint riêng: `POST
    /encounters/{encounter_id}/recordings` (`src/api/recordings.py`) — bảng
    `recordings` có phân quyền khác `transcripts` (admin đọc được metadata).
    """
    _require_open_encounter(encounter)

    try:
        # Đọc theo khối và dừng ngay khi vượt 5 MB, thay vì `await file.read()` gọn
        # hơn nhưng nạp trọn tệp vào bộ nhớ trước khi kịp kiểm.
        data = await read_within_limit(file.read)
        transcript, upload = create_uploaded_transcript(
            session,
            encounter=encounter,
            uploader=uploader,
            filename=file.filename,
            declared_mime_type=file.content_type,
            data=data,
        )
    except UploadRejectedError as rejected:
        # Mọi lỗi đều đã có câu tiếng Việt nói rõ phải làm gì; không lộ thông điệp
        # nội bộ của thư viện, cũng không để một tệp lạ làm sập request.
        raise HTTPException(status_code=rejected.http_status, detail=rejected.detail) from rejected

    session.commit()
    session.refresh(transcript)
    session.refresh(upload)

    return TranscriptUploadResponse(
        transcript_id=transcript.id,
        encounter_id=transcript.encounter_id,
        detected_type=upload.file_kind,  # type: ignore[arg-type]
        content=transcript.content,
        character_count=len(transcript.content),
        processing_status=transcript.processing_status,
        upload=TranscriptUploadMetadata.model_validate(upload),
    )


@router.get(
    "/encounters/{encounter_id}/transcripts",
    response_model=list[TranscriptSummary],
    dependencies=[ClinicianOnly],
)
def list_transcripts(
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)], session: DbSession
) -> list[TranscriptSummary]:
    """Danh sách transcript của ca khám, mới nhất trước. Không kèm nội dung."""
    query = select(Transcript).where(Transcript.encounter_id == encounter.id).order_by(Transcript.created_at.desc())
    return [
        TranscriptSummary(
            id=transcript.id,
            encounter_id=transcript.encounter_id,
            source=transcript.source,
            processing_status=transcript.processing_status,
            speaker_mapping_status=transcript.speaker_mapping_status,
            character_count=len(transcript.content),
            created_at=transcript.created_at,
        )
        for transcript in session.scalars(query).all()
    ]


@router.get("/transcripts/{transcript_id}", response_model=TranscriptResponse, dependencies=[ClinicianOnly])
def read_transcript(
    transcript: Annotated[Transcript, Depends(get_accessible_transcript)], session: DbSession
) -> TranscriptResponse:
    response = TranscriptResponse.model_validate(transcript)
    # Tra riêng thay vì khai relationship trên ORM: FK ở đây là FK ghép
    # (transcript_id, encounter_id), khai relationship cho nó cần primaryjoin viết
    # tay, mà chỗ duy nhất cần đọc là đúng một route này.
    response.upload = _upload_metadata(session, transcript.id)
    if transcript.source == RECORDING_SOURCE:
        diarization = TranscriptDiarizationView.model_validate(build_diarization_view(session, transcript.id))
        response.speaker_mapping = diarization.speaker_mapping
        response.speaker_assignments = diarization.speaker_assignments
        response.segments = diarization.segments
    return response


@router.patch(
    "/transcripts/{transcript_id}/utterances/{utterance_id}",
    response_model=TranscriptUtteranceItem,
    dependencies=[ClinicianOnly],
)
def update_transcript_utterance(
    utterance_id: str,
    payload: UpdateUtteranceTextRequest,
    request: Request,
    user: CurrentUser,
    transcript: Annotated[Transcript, Depends(get_accessible_transcript)],
    session: DbSession,
) -> TranscriptUtteranceItem:
    """Sửa chữ của một lượt thoại rồi dựng lại nội dung transcript.

    Cố ý không có điều kiện nào chặn: bác sĩ nghe lại và sửa được bất cứ lúc nào,
    kể cả sau khi đã sinh note. Bản đồ nguồn của note đọc từ snapshot v1 đóng
    băng lúc sinh nên note đã có không đổi theo.
    """

    try:
        utterance = update_utterance_text(
            session,
            transcript=transcript,
            utterance_id=utterance_id,
            text=payload.text,
        )
    except LookupError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error

    # Bệnh án không sửa lặng lẽ: ai sửa lượt nào, lúc nào, phải tra được. Nội dung
    # KHÔNG vào audit — bảng đó là PHI-free.
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.EDIT_TRANSCRIPT,
        target_type="transcript",
        target_id=transcript.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(utterance)
    return TranscriptUtteranceItem.model_validate(utterance)


@router.patch(
    "/transcripts/{transcript_id}/speaker-mapping",
    response_model=SpeakerMappingResponse,
    dependencies=[ClinicianOnly],
)
def update_speaker_mapping(
    payload: UpdateSpeakerMappingRequest,
    request: Request,
    user: CurrentUser,
    transcript: Annotated[Transcript, Depends(get_accessible_transcript)],
    session: DbSession,
) -> SpeakerMappingResponse:
    """Confirm or correct A/B roles without rerunning STT or an LLM."""

    try:
        confirm_transcript_speaker_mapping(
            session,
            transcript=transcript,
            mapping=payload.assignments,
            reviewer_user_id=user.id,
        )
    except SpeakerMappingConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except SpeakerMappingError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error

    diarization = TranscriptDiarizationView.model_validate(build_diarization_view(session, transcript.id))
    response = SpeakerMappingResponse(
        transcript_id=transcript.id,
        content=transcript.content,
        processing_status=transcript.processing_status,
        speaker_mapping_status=transcript.speaker_mapping_status,
        speaker_mapping=diarization.speaker_mapping,
        speaker_assignments=diarization.speaker_assignments,
        segments=diarization.segments,
    )
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.CONFIRM_TRANSCRIPT_SPEAKERS,
        target_type="transcript",
        target_id=transcript.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    return response


def _upload_metadata(session: Session, transcript_id: uuid.UUID) -> TranscriptUploadMetadata | None:
    upload = session.scalars(
        select(TranscriptUpload).where(TranscriptUpload.transcript_id == transcript_id)
    ).one_or_none()
    return TranscriptUploadMetadata.model_validate(upload) if upload is not None else None


# Dùng ở tài liệu OpenAPI để frontend biết chính xác bộ phần mở rộng được nhận.
__all__ = ["router", "SUPPORTED_EXTENSIONS"]
