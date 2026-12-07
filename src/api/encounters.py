"""CRUD ca khám có kiểm soát quyền sở hữu (BL-004, BL-010)."""

from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select

from src.api.deps import CurrentUser, DbSession, get_accessible_encounter, require_roles
from src.models.database import AuditAction, Encounter, EncounterStatus, Note, NoteStatus, Patient, User, UserRole
from src.models.schemas import CreateEncounterRequest, EncounterResponse, UpdateEncounterRequest
from src.services.audit import append_audit_log, client_ip_address

router = APIRouter(prefix="/encounters", tags=["encounters"])


def _age_in_years(date_of_birth: date, *, today: date | None = None) -> int:
    """Tuổi tròn theo năm dương lịch — chưa tới ngày sinh trong năm nay thì trừ 1."""
    today = today or datetime.now(UTC).date()
    years = today.year - date_of_birth.year
    if (today.month, today.day) < (date_of_birth.month, date_of_birth.day):
        years -= 1
    return years


def _with_names(encounter: Encounter, session: DbSession, user: User) -> EncounterResponse:
    """Gắn tên bệnh nhân và bác sĩ vào response để giao diện khỏi hiện UUID.

    `patient_name`/`patient_age` chỉ đi kèm khi người đọc là bác sĩ: `legal_name`
    và `date_of_birth` là PHI, còn admin chỉ có quyền đọc metadata của `patients`
    (database_guide.md mục 4). `patient_identifier` (mã hồ sơ) và `patient_gender`
    không phải PHI nên vẫn gửi cho cả hai.
    """
    response = EncounterResponse.model_validate(encounter)
    patient = session.get(Patient, encounter.patient_id)
    clinician = session.get(User, encounter.clinician_id)

    if patient is not None:
        response.patient_identifier = patient.patient_identifier
        response.patient_gender = patient.gender
        if user.role != UserRole.ADMIN.value:
            response.patient_name = patient.legal_name
            response.patient_date_of_birth = patient.date_of_birth
            if patient.date_of_birth is not None:
                response.patient_age = _age_in_years(patient.date_of_birth)
    if clinician is not None:
        response.clinician_name = clinician.display_name
    return response


@router.get("", response_model=list[EncounterResponse])
def list_encounters(user: CurrentUser, session: DbSession) -> list[EncounterResponse]:
    """Danh sách ca khám (Clinician chỉ thấy ca của mình, Admin thấy tất cả)."""
    query = select(Encounter).where(Encounter.deleted_at.is_(None)).order_by(Encounter.occurred_at.desc())
    if user.role != UserRole.ADMIN.value:
        query = query.where(Encounter.clinician_id == user.id)
    return [_with_names(encounter, session, user) for encounter in session.scalars(query).all()]


@router.get("/{encounter_id}", response_model=EncounterResponse)
def read_encounter(
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    user: CurrentUser,
    session: DbSession,
) -> EncounterResponse:
    return _with_names(encounter, session, user)


@router.post(
    "",
    response_model=EncounterResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(UserRole.CLINICIAN))],
)
def create_encounter(
    payload: CreateEncounterRequest, request: Request, user: CurrentUser, session: DbSession
) -> EncounterResponse:
    """Tạo ca khám mới (clinician_id luôn lấy từ token)."""
    if session.get(Patient, payload.patient_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy bệnh nhân")

    encounter = Encounter(
        patient_id=payload.patient_id,
        clinician_id=user.id,
        occurred_at=payload.occurred_at,
        encounter_type=payload.encounter_type,
    )
    session.add(encounter)
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.CREATE_ENCOUNTER,
        target_type="encounter",
        target_id=encounter.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(encounter)
    return _with_names(encounter, session, user)


@router.patch(
    "/{encounter_id}",
    response_model=EncounterResponse,
    dependencies=[Depends(require_roles(UserRole.CLINICIAN))],
)
def update_encounter(
    payload: UpdateEncounterRequest,
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    user: CurrentUser,
    session: DbSession,
) -> EncounterResponse:
    """Cập nhật thông tin ca khám của chính mình."""
    if payload.status == EncounterStatus.OPEN.value:
        has_signed_note = session.scalar(
            select(Note.id).where(Note.encounter_id == encounter.id, Note.status == NoteStatus.APPROVED.value).limit(1)
        )
        if has_signed_note is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ca khám đã có note ký duyệt; không thể mở lại.",
            )
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(encounter, field, value)
    session.commit()
    session.refresh(encounter)
    return _with_names(encounter, session, user)


@router.delete(
    "/{encounter_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_roles(UserRole.CLINICIAN))],
)
def delete_encounter(
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> None:
    """Xoá mềm ca khám tạo nhầm. Còn note đã ký thì từ chối — cùng luật C1 với note."""
    has_signed_note = session.scalar(
        select(Note.id).where(Note.encounter_id == encounter.id, Note.status == NoteStatus.APPROVED.value).limit(1)
    )
    if has_signed_note is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ca khám đã có note ký duyệt; không xoá được.",
        )

    encounter.deleted_at = datetime.now(UTC)
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.DELETE_ENCOUNTER,
        target_type="encounter",
        target_id=encounter.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
