"""Sửa thông tin bệnh nhân có versioning.

Hồ sơ y tế không được xoá — bác sĩ gõ sai tên/ngày sinh thì sửa bằng cách tạo
một bản mới đè lên `patients`, còn bản cũ được giữ lại trong `patient_versions`
để tra được "trước khi sửa nó là gì, ai sửa, lúc nào". Cùng khuôn với
`NoteVersion`/`snapshot_note` (`src/services/note_review.py`) đã dùng cho note.
"""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.models.database import Patient, PatientVersion

SNAPSHOT_FIELDS = ("legal_name", "date_of_birth", "gender")


def snapshot_patient(
    session: Session, *, patient: Patient, actor_user_id: uuid.UUID, change_reason: str
) -> PatientVersion:
    """Ghi một dòng `patient_versions` với giá trị HIỆN TẠI của `patient`.

    Gọi hàm này TRƯỚC khi sửa `patient` — snapshot phải chụp đúng bản sắp bị
    thay, không phải bản mới vừa ghi đè. Không commit — người gọi giữ ranh giới
    transaction, giống `snapshot_note`. Người gọi phải giữ row lock trên
    `patients` tương ứng trước khi đọc version hiện tại; route PATCH thực hiện
    việc này bằng `session.refresh(..., with_for_update=True)`.
    """
    current_max = session.scalar(
        select(func.max(PatientVersion.version_number)).where(PatientVersion.patient_id == patient.id)
    )
    snapshot: dict[str, Any] = {
        "legal_name": patient.legal_name,
        "date_of_birth": patient.date_of_birth.isoformat() if patient.date_of_birth else None,
        "gender": patient.gender,
    }

    version = PatientVersion(
        patient_id=patient.id,
        changed_by_user_id=actor_user_id,
        version_number=(current_max or 0) + 1,
        content_snapshot=snapshot,
        change_reason=change_reason,
    )
    session.add(version)
    return version


def list_patient_versions(session: Session, patient_id: uuid.UUID) -> list[PatientVersion]:
    """Lịch sử sửa của một bệnh nhân, mới nhất trước."""
    query = (
        select(PatientVersion)
        .where(PatientVersion.patient_id == patient_id)
        .order_by(PatientVersion.version_number.desc())
    )
    return list(session.scalars(query).all())
