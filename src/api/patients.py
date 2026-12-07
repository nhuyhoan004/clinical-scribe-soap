"""Liệt kê và tạo bệnh nhân.

Vì sao cần: `POST /encounters` đòi `patient_id` dạng UUID, mà trước đây không có
route nào liệt kê bệnh nhân — nên giao diện phải bắt bác sĩ gõ tay một UUID, và gõ
sai thì nhận 404 "Không tìm thấy bệnh nhân". Trên thực tế không ai tạo được ca khám
mới, kể cả để thử demo.

`POST` cố ý **không** phải "luôn tạo mới": gõ lại tên một bệnh nhân đã có thì nó
trả về hồ sơ cũ kèm `reused: true`. Ở quầy tiếp nhận, người ta gõ tên trước rồi mới
nhớ ra bệnh nhân này đã đến lần trước — mà tách một người thành hai hồ sơ là làm mất
tiền sử bệnh, thứ tệ hơn nhiều so với một cú bấm dư.
"""

import re
import uuid as uuid_module
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import func, or_, select

from src.api.deps import CurrentUser, DbSession
from src.models.database import AuditAction, Encounter, Patient, UserRole
from src.models.schemas import CreatePatientRequest, PatientSummary, PatientVersionItem, UpdatePatientRequest
from src.services.audit import append_audit_log, client_ip_address
from src.services.patients import list_patient_versions, snapshot_patient

router = APIRouter(prefix="/patients", tags=["patients"])

# Khoảng trắng liền nhau gộp thành một, để "Trần  Văn Dũng" và "Trần Văn Dũng" là
# cùng một người khi đối chiếu tên.
_SPACES = re.compile(r"\s+")


def _normalized(name: str) -> str:
    return _SPACES.sub(" ", name).strip().lower()


@router.get("", response_model=list[PatientSummary])
def list_patients(user: CurrentUser, session: DbSession) -> list[PatientSummary]:
    """Bệnh nhân mà người đang đăng nhập được đọc, xếp theo mã hồ sơ.

    Phạm vi của bác sĩ: bệnh nhân **do chính mình tạo** (`database_guide.md` mục 7
    ghi quyền của clinician trên `patients` là `C R U (mình)`), CỘNG bệnh nhân mà
    mình đang có ca khám. Mệnh đề thứ hai không mở thêm gì: `GET /encounters` đã
    trả về `patient_name` của đúng những bệnh nhân đó rồi. Không có nó thì bác sĩ
    được giao ca khám của bệnh nhân người khác tạo sẽ thấy danh sách rỗng.

    Danh sách dùng chung cho cả phòng khám thì phải là một quyết định có chủ ý —
    nó nới ranh giới đã ghi trong guide, không phải thứ để lặng lẽ thêm vào đây.
    """
    patients = session.scalars(_visible_patients(user).order_by(Patient.patient_identifier)).all()

    # Admin: bỏ hẳn hai cột PHI thay vì tin vào việc giao diện không hiện chúng.
    if user.role == UserRole.ADMIN.value:
        return [
            PatientSummary(id=patient.id, patient_identifier=patient.patient_identifier, gender=patient.gender)
            for patient in patients
        ]
    return [PatientSummary.model_validate(patient) for patient in patients]


def _visible_patients(user: CurrentUser):
    """Cùng phạm vi cho cả `GET` và `POST` — tránh hai luật đọc lệch nhau."""
    query = select(Patient)
    if user.role != UserRole.ADMIN.value:
        mine = select(Encounter.patient_id).where(Encounter.clinician_id == user.id)
        query = query.where(or_(Patient.created_by_user_id == user.id, Patient.id.in_(mine)))
    return query


def _next_identifier(session: DbSession) -> str:
    """Mã hồ sơ tự sinh: `BN-<năm>-<6 hex>`.

    Không đánh số tăng dần: đếm rồi cộng một là hai người tiếp nhận cùng lúc sẽ
    nhận cùng một số, và `patient_identifier` là UNIQUE nên người thứ hai gặp lỗi
    ngay giữa lúc khám. Phần hex lấy từ uuid4 nên không cần khoá bảng.

    Vẫn kiểm lại một vòng: xác suất trùng gần như không, nhưng "gần như không" mà
    xảy ra thì lỗi hiện ra ở chỗ chẳng liên quan gì.
    """
    year = datetime.now(UTC).year
    for _ in range(5):
        candidate = f"BN-{year}-{uuid_module.uuid4().hex[:6].upper()}"
        if session.scalar(select(Patient.id).where(Patient.patient_identifier == candidate)) is None:
            return candidate
    raise RuntimeError("Không sinh được mã hồ sơ chưa dùng sau 5 lần thử")


@router.post("", response_model=PatientSummary)
def create_patient(
    payload: CreatePatientRequest,
    response: Response,
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> PatientSummary:
    """Tạo bệnh nhân, hoặc trả về hồ sơ đã có nếu trùng.

    Trả **200** khi dùng lại hồ sơ cũ và **201** khi thật sự tạo mới, để phía gọi
    phân biệt được mà không phải đọc cờ trong body.

    Hai đường dùng lại, theo thứ tự:

    1. `patient_identifier` được gửi lên và đã tồn tại → chính hồ sơ đó. Mã hồ sơ
       là UNIQUE nên đây là đối chiếu chắc chắn.
    2. Trùng `legal_name` (bỏ qua hoa/thường và khoảng trắng lặp) trong phạm vi
       bệnh nhân người này đọc được.

    Đối chiếu theo tên có thể GỘP SAI hai người trùng tên — chuyện rất thường ở
    tên Việt. Chấp nhận ở đây vì đổi lại là tránh tách một người thành hai hồ sơ,
    và vì hộp thoại hiện rõ "đã có sẵn, dùng lại" để bác sĩ thấy mà sửa. Cần chính
    xác hơn thì phải có thêm ngày sinh hoặc số điện thoại làm khoá — đó là thay đổi
    có chủ ý, không phải mặc định lặng lẽ.

    Chỉ bác sĩ: `legal_name` là PHI, admin không được ghi (`database_guide.md` mục 7).
    """
    if user.role == UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin không tạo được hồ sơ bệnh nhân",
        )

    if payload.patient_identifier:
        identifier = payload.patient_identifier.strip()
        if not identifier:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Mã hồ sơ không được chỉ gồm khoảng trắng",
            )
        existing = session.scalar(select(Patient).where(Patient.patient_identifier == identifier))
        if existing is not None:
            return _reused(existing)
    else:
        identifier = _next_identifier(session)

    name = _SPACES.sub(" ", payload.legal_name).strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Tên bệnh nhân không được chỉ gồm khoảng trắng",
        )

    by_name = session.scalar(
        _visible_patients(user).where(func.lower(Patient.legal_name) == _normalized(name)).order_by(Patient.created_at)
    )
    if by_name is not None:
        return _reused(by_name)

    patient = Patient(
        patient_identifier=identifier,
        legal_name=name,
        gender=payload.gender,
        date_of_birth=payload.date_of_birth,
        created_by_user_id=user.id,
    )
    session.add(patient)
    session.flush()
    # Chỉ ghi audit khi THẬT SỰ tạo mới: dùng lại hồ sơ cũ không phải một lần tạo,
    # và ghi cả hai làm nhật ký nói sai số hồ sơ đã sinh ra.
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.CREATE_PATIENT,
        target_type="patient",
        target_id=patient.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(patient)

    response.status_code = status.HTTP_201_CREATED
    return PatientSummary.model_validate(patient)


def _reused(patient: Patient) -> PatientSummary:
    summary = PatientSummary.model_validate(patient)
    summary.reused = True
    return summary


def _get_owned_patient(
    patient_id: uuid_module.UUID,
    user: CurrentUser,
    session: DbSession,
    *,
    for_update: bool = False,
) -> Patient:
    """Bệnh nhân do CHÍNH người này tạo — phạm vi SỬA, hẹp hơn phạm vi ĐỌC.

    `_visible_patients` cho đọc cả bệnh nhân mình đang có ca khám (không phải
    người tạo); sửa thì không — `database_guide.md` mục 7 ghi quyền `U` của
    clinician trên `patients` là "(mình)", tức chỉ người tạo mới sửa được.
    """
    patient = session.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy bệnh nhân")
    if user.role == UserRole.ADMIN.value or patient.created_by_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ bác sĩ đã lập hồ sơ này mới sửa được",
        )
    if for_update:
        # Serialize version-number allocation for this patient. The row lock is
        # held until the request transaction commits or rolls back, so another
        # concurrent PATCH cannot read the same max(version_number).
        session.refresh(patient, with_for_update=True)
    return patient


@router.patch("/{patient_id}", response_model=PatientSummary)
def update_patient(
    patient_id: uuid_module.UUID,
    payload: UpdatePatientRequest,
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> PatientSummary:
    """Sửa thông tin bệnh nhân gõ sai — TẠO BẢN MỚI đè lên, không xoá bản cũ.

    Hồ sơ y tế không được xoá; bản trước lần sửa này vẫn tra được ở
    `GET /patients/{id}/versions`. Chỉ bác sĩ đã lập hồ sơ mới sửa được — cùng
    ranh giới với `POST /patients` (`legal_name` là PHI, admin không được ghi).
    """
    patient = _get_owned_patient(patient_id, user, session, for_update=True)

    changes = payload.model_dump(exclude_unset=True)
    if "legal_name" in changes:
        name = _SPACES.sub(" ", changes["legal_name"]).strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Tên bệnh nhân không được chỉ gồm khoảng trắng",
            )
        changes["legal_name"] = name

    changed_fields = [field for field, value in changes.items() if getattr(patient, field) != value]
    if not changed_fields:
        return PatientSummary.model_validate(patient)

    # Chụp bản TRƯỚC khi ghi đè — phải gọi trước vòng `setattr` dưới đây.
    snapshot_patient(
        session,
        patient=patient,
        actor_user_id=user.id,
        change_reason=f"Sửa: {', '.join(changed_fields)}",
    )

    for field in changed_fields:
        setattr(patient, field, changes[field])
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.EDIT_PATIENT,
        target_type="patient",
        target_id=patient.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(patient)
    return PatientSummary.model_validate(patient)


@router.get("/{patient_id}/versions", response_model=list[PatientVersionItem])
def read_patient_versions(
    patient_id: uuid_module.UUID, user: CurrentUser, session: DbSession
) -> list[PatientVersionItem]:
    """Lịch sử sửa, mới nhất trước — mỗi dòng là bản TRƯỚC một lần `PATCH`.

    Phạm vi đọc như `GET /patients` (`_visible_patients`): rộng hơn phạm vi sửa,
    gồm cả bệnh nhân mình đang có ca khám chứ không chỉ người mình tạo. Admin
    không đọc được — `legal_name`/`date_of_birth` là PHI.
    """
    if user.role == UserRole.ADMIN.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin không đọc được lịch sử PHI")

    patient = session.scalar(_visible_patients(user).where(Patient.id == patient_id))
    if patient is None:
        if session.get(Patient, patient_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy bệnh nhân")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Không có quyền xem bệnh nhân này")

    return [
        PatientVersionItem(
            version_number=version.version_number,
            legal_name=version.content_snapshot.get("legal_name"),
            date_of_birth=version.content_snapshot.get("date_of_birth"),
            gender=version.content_snapshot.get("gender"),
            change_reason=version.change_reason,
            changed_by_user_id=version.changed_by_user_id,
            created_at=version.created_at,
        )
        for version in list_patient_versions(session, patient.id)
    ]
