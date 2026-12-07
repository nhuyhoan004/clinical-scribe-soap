import uuid
from datetime import UTC, date, datetime
from io import BytesIO

from pypdf import PdfReader

from src.services.note_document import (
    SignedAttestationDocument,
    SignedEncounterDocument,
    SignedICDCodeDocument,
    SignedNoteDocument,
    SignedPatientDocument,
    SignedSOAPDocument,
)
from src.services.note_pdf import _diagnosis_text, render_signed_note_pdf


def _document(*, long_plan: bool = False) -> SignedNoteDocument:
    clinician_id = uuid.uuid4()
    return SignedNoteDocument(
        note_id=uuid.uuid4(),
        note_version_number=3,
        note_type="initial",
        patient=SignedPatientDocument(
            id=uuid.uuid4(),
            identifier="BN-00042",
            legal_name="Nguyễn Văn An",
            date_of_birth=date(1988, 6, 12),
            gender="male",
        ),
        encounter=SignedEncounterDocument(
            id=uuid.uuid4(),
            encounter_type="Khám nội tổng quát",
            occurred_at=datetime(2026, 8, 26, 2, 15, tzinfo=UTC),
        ),
        soap=SignedSOAPDocument(
            subjective="Đau đầu 2 ngày & buồn nôn <nhẹ>.",
            objective="Huyết áp 120/80 mmHg.\nNhiệt độ 37,2 độ C.",
            assessment="Đau đầu chưa xác định nguyên nhân.",
            plan=("Theo dõi triệu chứng và tái khám. " * 500 if long_plan else "Theo dõi và tái khám sau 3 ngày."),
        ),
        accepted_icd_codes=[
            SignedICDCodeDocument(
                code="R51.9",
                description="Đau đầu, không xác định",
                coding_system="ICD-10",
            )
        ],
        attestation=SignedAttestationDocument(
            signer_id=clinician_id,
            signer_display_name="BS. Trần Minh",
            signed_at=datetime(2026, 8, 26, 3, 45, tzinfo=UTC),
        ),
    )


def _text(pdf_bytes: bytes) -> tuple[PdfReader, str]:
    reader = PdfReader(BytesIO(pdf_bytes))
    return reader, "\n".join(page.extract_text() or "" for page in reader.pages)


def test_signed_note_pdf_contains_vietnamese_soap_icd_and_attestation():
    pdf_bytes = render_signed_note_pdf(_document())

    reader, text = _text(pdf_bytes)

    assert pdf_bytes.startswith(b"%PDF")
    assert len(reader.pages) >= 1
    assert "Nguyễn Văn An" in text
    assert "Đau đầu 2 ngày & buồn nôn <nhẹ>." in text
    assert "R51.9" in text
    assert "BS. Trần Minh" in text
    assert "PHIẾU GHI CHÚ LÂM SÀNG" in text
    assert "Soapy" in text
    assert "BÁC SĨ KÝ DUYỆT" in text
    assert "Mã khám:" in text
    assert "- Đau đầu 2 ngày" in text
    assert "không thay thế chữ ký số hoặc chứng thư số" in text


def test_signed_note_pdf_paginates_long_content_without_dropping_the_plan():
    reader, text = _text(render_signed_note_pdf(_document(long_plan=True)))

    assert len(reader.pages) > 1
    assert "KẾ HOẠCH (PLAN)" in text
    # Extractors insert newlines at visual wraps, so count a stable token rather
    # than requiring each repeated sentence to remain contiguous.
    assert text.count("Theo") == 500
    assert text.count("tái") == 500
    assert all((page.extract_text() or "").strip() for page in reader.pages)


def test_signed_note_pdf_removes_redundant_assessment_heading_from_diagnosis():
    assert _diagnosis_text("ĐÁNH GIÁ\nViêm phế quản cấp") == "Viêm phế quản cấp"
    assert _diagnosis_text("A. ASSESSMENT\nViêm phế quản cấp") == "Viêm phế quản cấp"


def test_signed_note_pdf_does_not_bullet_uppercase_soap_subheadings():
    document = _document()
    document.soap.subjective = "LÝ DO KHÁM\nHo khan\nBỆNH SỬ\nĐau họng 3 ngày"

    _reader, text = _text(render_signed_note_pdf(document))

    assert "- LÝ DO KHÁM" not in text
    assert "- BỆNH SỬ" not in text
    assert "- Ho khan" in text
    assert "- Đau họng 3 ngày" in text
