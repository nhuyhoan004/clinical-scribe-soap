from io import BytesIO

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from src.models.database import (
    AuditAction,
    AuditLog,
    IcdSuggestionStatus,
    NoteStatus,
    NoteVersion,
    Patient,
    UserRole,
)

pytestmark = pytest.mark.asyncio

SIGN_PAYLOAD = {"reviewed_content": True, "reviewed_icd": True}


def pdf_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/pdf"


def sign_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/sign"


async def test_signed_note_pdf_uses_immutable_snapshot_and_writes_phi_free_audit(
    api,
    auth_headers,
    db_session,
    user_factory,
    encounter_factory,
    note_factory,
    icd_suggestion_factory,
):
    doctor = user_factory(display_name="BS. Nguyễn Minh")
    encounter = encounter_factory(doctor)
    patient = db_session.get(Patient, encounter.patient_id)
    patient.legal_name = "Nguyễn Văn Bản Gốc"
    note = note_factory(encounter, doctor)
    accepted = icd_suggestion_factory(
        note,
        status=IcdSuggestionStatus.ACCEPTED,
        description="Đau đầu, không xác định",
        rank=1,
    )
    rejected = icd_suggestion_factory(
        note,
        status=IcdSuggestionStatus.REJECTED,
        description="Chẩn đoán không được chọn",
        rank=2,
    )
    db_session.commit()
    headers = await auth_headers(doctor)

    signed = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)
    assert signed.status_code == 200, signed.text

    version = db_session.scalar(select(NoteVersion).where(NoteVersion.note_id == note.id))
    document_snapshot = version.content_snapshot["document_snapshot"]
    assert document_snapshot["patient"]["legal_name"] == "Nguyễn Văn Bản Gốc"
    assert [item["description"] for item in document_snapshot["accepted_icd_codes"]] == ["Đau đầu, không xác định"]
    assert str(accepted.id) not in str(document_snapshot)
    assert str(rejected.id) not in str(document_snapshot)

    patient.legal_name = "Tên đã sửa sau khi ký"
    db_session.commit()

    response = await api.get(pdf_url(note.id), headers=headers)
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store, private"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert f"clinical-note-{note.id}.pdf" in response.headers["content-disposition"]

    reader = PdfReader(BytesIO(response.content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Nguyễn Văn Bản Gốc" in text
    assert "Tên đã sửa sau khi ký" not in text
    assert "Đau đầu, không xác định" in text
    assert "Chẩn đoán không được chọn" not in text

    export_event = db_session.scalar(
        select(AuditLog).where(
            AuditLog.note_id == note.id,
            AuditLog.action == AuditAction.EXPORT_NOTE_PDF.value,
        )
    )
    assert export_event is not None
    assert export_event.changed_fields is None


async def test_draft_note_cannot_be_exported(
    api,
    auth_headers,
    user_factory,
    encounter_factory,
    note_factory,
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.get(pdf_url(note.id), headers=await auth_headers(doctor))

    assert response.status_code == 409


async def test_signed_legacy_note_without_document_snapshot_is_not_reconstructed(
    api,
    auth_headers,
    user_factory,
    encounter_factory,
    note_factory,
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor, status=NoteStatus.APPROVED, signer=doctor)

    response = await api.get(pdf_url(note.id), headers=await auth_headers(doctor))

    assert response.status_code == 409
    assert "chưa có snapshot" in response.json()["detail"]


async def test_other_clinician_and_admin_cannot_export_signed_note(
    api,
    auth_headers,
    user_factory,
    encounter_factory,
    note_factory,
):
    owner = user_factory()
    intruder = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(owner), owner)
    owner_headers = await auth_headers(owner)
    assert (await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=owner_headers)).status_code == 200

    intruder_response = await api.get(pdf_url(note.id), headers=await auth_headers(intruder))
    admin_response = await api.get(pdf_url(note.id), headers=await auth_headers(admin))

    assert intruder_response.status_code == 403
    assert admin_response.status_code == 403


async def test_pdf_export_requires_authentication(api, user_factory, encounter_factory, note_factory):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    assert (await api.get(pdf_url(note.id))).status_code == 401
