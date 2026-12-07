"""API tải tệp transcript (BL-012).

Quyền, mã lỗi và ranh giới PHI đi theo đúng BL-011: `transcripts` là clinician-only,
admin không có quyền nào — kể cả trên đường upload, vì tên tệp cũng có thể là PHI.
"""

import hashlib
import uuid
from io import BytesIO
from pathlib import Path

import docx
import pytest
from sqlalchemy import select

from src.models.database import AuditLog, EncounterStatus, TranscriptUpload, UserRole
from src.services import transcript_uploads
from src.services.transcript_uploads import MAX_UPLOAD_BYTES
from src.services.transcripts import MAX_TRANSCRIPT_CHARS

pytestmark = pytest.mark.asyncio

DIALOGUE = "BS: Chào anh.\nBN: Tôi bị đau đầu 2 ngày, sốt 38 độ C."


def docx_bytes(paragraphs: list[str]) -> bytes:
    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def upload_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Đổi thư mục lưu trữ sang tmp_path — test không được ghi vào volume thật."""
    root = tmp_path / "transcript-uploads"
    monkeypatch.setattr(transcript_uploads, "upload_dir", lambda: root)
    return root


def upload_url(encounter_id: uuid.UUID | str) -> str:
    return f"/api/v1/encounters/{encounter_id}/transcripts/upload"


# ---- Đường thành công --------------------------------------------------------


async def test_clinician_uploads_txt_file(api, auth_headers, user_factory, encounter_factory, upload_root):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["encounter_id"] == str(encounter.id)
    assert body["detected_type"] == "txt"
    assert body["review_status"] == "pending_review"
    assert body["processing_status"] == "ready"
    # Chuẩn hoá của BL-014 vẫn chạy y như đường dán tay.
    assert "Bác sĩ:" in body["content"]
    assert "38 °C" in body["content"]
    assert body["character_count"] == len(body["content"])
    assert body["upload"]["original_filename"] == "hoi-thoai.txt"
    assert body["upload"]["size_bytes"] == len(DIALOGUE.encode())


async def test_clinician_uploads_markdown_file(api, auth_headers, user_factory, encounter_factory, upload_root):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("ghi-chu.md", f"# Buổi khám\n\n{DIALOGUE}".encode(), "text/markdown")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["detected_type"] == "md"
    # Markdown giữ nguyên văn: không render, không bỏ dấu #.
    assert "# Buổi khám" in body["content"]


async def test_clinician_uploads_docx_and_paragraphs_become_plain_text(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    data = docx_bytes(["BS: Chào anh.", "", "BN: Tôi bị đau đầu 2 ngày, sốt 38 độ C."])

    response = await api.post(
        upload_url(encounter.id),
        files={
            "file": (
                "benh-an.docx",
                data,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["detected_type"] == "docx"
    assert body["content"].splitlines() == [
        "Bác sĩ: Chào anh.",
        "Bệnh nhân: Tôi bị đau đầu 2 ngày, sốt 38 °C.",
    ]


async def test_uploaded_transcript_is_available_for_review_before_any_ai_step(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    """Nội dung trích ra đọc lại được đầy đủ để bác sĩ rà soát; nguồn ghi rõ là `upload`."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    headers = await auth_headers(clinician)

    created = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
        headers=headers,
    )
    transcript_id = created.json()["transcript_id"]

    listed = await api.get(f"/api/v1/encounters/{encounter.id}/transcripts", headers=headers)
    assert listed.status_code == 200
    assert [row["source"] for row in listed.json()] == ["upload"]

    detail = await api.get(f"/api/v1/transcripts/{transcript_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["content"] == created.json()["content"]
    # `raw_content` giữ đúng chữ trích ra từ tệp, chưa chuẩn hoá.
    assert body["raw_content"] == DIALOGUE
    assert body["upload"]["original_filename"] == "hoi-thoai.txt"
    assert body["upload"]["file_kind"] == "txt"


async def test_pasted_transcript_reports_no_upload_metadata(api, auth_headers, user_factory, encounter_factory):
    """BL-011 không hồi quy: transcript dán tay vẫn đọc được và `upload` là null."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    headers = await auth_headers(clinician)

    created = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": DIALOGUE},
        headers=headers,
    )
    assert created.status_code == 201, created.text

    detail = await api.get(f"/api/v1/transcripts/{created.json()['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["upload"] is None
    assert detail.json()["source"] == "paste"


# ---- Tệp không dùng được -----------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "mime"),
    [
        ("benh-an.pdf", "application/pdf"),
        ("benh-an.doc", "application/msword"),
        ("benh-an.txt.exe", "application/octet-stream"),
        ("khong-co-duoi", "text/plain"),
    ],
)
async def test_unsupported_extension_is_rejected(
    api, auth_headers, user_factory, encounter_factory, upload_root, filename, mime
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": (filename, DIALOGUE.encode(), mime)},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 415, response.text
    assert ".docx" in response.json()["detail"]
    assert list(upload_root.rglob("*")) == []


async def test_declared_mime_type_alone_decides_nothing(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    """MIME khai là .docx nhưng phần mở rộng là .pdf -> vẫn chặn; và ngược lại."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    headers = await auth_headers(clinician)

    lying = await api.post(
        upload_url(encounter.id),
        files={
            "file": (
                "thuc-te-la-pdf.pdf",
                DIALOGUE.encode(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=headers,
    )
    assert lying.status_code == 415

    honest_extension = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "application/octet-stream")},
        headers=headers,
    )
    assert honest_extension.status_code == 201, honest_extension.text
    assert honest_extension.json()["upload"]["file_kind"] == "txt"


async def test_file_over_five_megabytes_is_rejected(api, auth_headers, user_factory, encounter_factory, upload_root):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("qua-lon.txt", b"a" * (MAX_UPLOAD_BYTES + 1), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 413, response.text
    assert "5 MB" in response.json()["detail"]
    assert list(upload_root.rglob("*")) == []


async def test_corrupt_docx_is_rejected(api, auth_headers, user_factory, encounter_factory, upload_root):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("hong.docx", b"day khong phai zip", "application/octet-stream")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text
    assert "docx" in response.json()["detail"]
    assert list(upload_root.rglob("*")) == []


async def test_non_utf8_text_is_rejected(api, auth_headers, user_factory, encounter_factory, upload_root):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("sai-bang-ma.txt", "Chào anh".encode("cp1258"), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text
    assert "UTF-8" in response.json()["detail"]


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("rong.txt", b""),
        ("toan-khoang-trang.txt", b"   \n\t\n"),
        ("rong.md", b"\n\n"),
    ],
)
async def test_empty_or_whitespace_only_content_is_rejected(
    api, auth_headers, user_factory, encounter_factory, upload_root, filename, payload
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": (filename, payload, "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text
    assert list(upload_root.rglob("*")) == []


async def test_docx_with_no_text_paragraphs_is_rejected(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("rong.docx", docx_bytes(["   ", ""]), "application/octet-stream")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text


async def test_content_longer_than_the_transcript_limit_is_rejected(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    """Cùng giới hạn 5.000 ký tự với đường dán tay — upload không được là cửa sau."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("dai.txt", b"a" * (MAX_TRANSCRIPT_CHARS + 1), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text
    assert str(MAX_TRANSCRIPT_CHARS) in response.json()["detail"]
    assert list(upload_root.rglob("*")) == []


# ---- Lưu trữ và metadata -----------------------------------------------------


async def test_original_file_is_retained_with_metadata(
    api, auth_headers, user_factory, encounter_factory, upload_root, db_session
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    data = docx_bytes(["BS: Chào anh.", "BN: Tôi đau bụng."])

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("benh-an.docx", data, "application/octet-stream")},
        headers=await auth_headers(clinician),
    )
    assert response.status_code == 201, response.text
    transcript_id = uuid.UUID(response.json()["transcript_id"])

    row = db_session.scalars(select(TranscriptUpload).where(TranscriptUpload.transcript_id == transcript_id)).one()
    assert row.encounter_id == encounter.id
    assert row.uploaded_by_user_id == clinician.id
    assert row.file_kind == "docx"
    assert row.original_filename == "benh-an.docx"
    assert row.size_bytes == len(data)
    assert row.declared_mime_type == "application/octet-stream"
    assert row.created_at is not None

    # Tệp gốc còn nguyên trên đĩa, đúng từng byte, và hash khớp.
    stored = upload_root / row.storage_uri
    assert stored.read_bytes() == data
    assert row.checksum_sha256 == hashlib.sha256(data).hexdigest()
    # Đường dẫn do server sinh: không mang tên tệp người dùng gửi lên.
    assert "benh-an" not in row.storage_uri


async def test_path_traversal_filename_cannot_escape_the_storage_directory(
    api, auth_headers, user_factory, encounter_factory, upload_root, db_session, tmp_path
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    victim = tmp_path / "victim.txt"
    victim.write_text("khong duoc ghi de", encoding="utf-8")

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("../../victim.txt", DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 201, response.text
    # Tên lưu vào CSDL đã bị lột hết phần thư mục.
    assert response.json()["upload"]["original_filename"] == "victim.txt"

    row = db_session.scalars(select(TranscriptUpload)).all()[-1]
    assert ".." not in row.storage_uri
    written = [path for path in upload_root.rglob("*") if path.is_file()]
    assert len(written) == 1
    assert upload_root.resolve() in written[0].resolve().parents
    # Tệp ngoài thư mục lưu trữ không bị chạm tới.
    assert victim.read_text(encoding="utf-8") == "khong duoc ghi de"


async def test_upload_leaves_no_transcript_text_or_filename_in_audit_payloads(
    api, auth_headers, user_factory, encounter_factory, upload_root, db_session
):
    """Nhật ký kiểm toán là PHI-free: không chứa nội dung transcript, không chứa tên tệp."""
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    secret_filename = "benh-nhan-nguyen-van-a.txt"

    before = db_session.scalars(select(AuditLog)).all()
    response = await api.post(
        upload_url(encounter.id),
        files={"file": (secret_filename, DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(clinician),
    )
    assert response.status_code == 201, response.text

    after = db_session.scalars(select(AuditLog)).all()
    # Upload cố tình không phát audit event (xem docs/evidence/BL-012.md); những
    # dòng mới nếu có chỉ đến từ lượt đăng nhập của fixture.
    for row in after:
        haystack = " ".join(
            str(value)
            for value in (
                row.action,
                row.target_type,
                row.ip_address,
                row.changed_fields,
                row.legacy_action,
                row.legacy_metadata,
            )
            if value is not None
        )
        assert secret_filename not in haystack
        assert "đau đầu" not in haystack
        assert DIALOGUE not in haystack
    assert len(after) >= len(before)


# ---- Phân quyền và trạng thái ca khám ----------------------------------------


async def test_clinician_cannot_upload_into_another_clinicians_encounter(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    owner = user_factory()
    intruder = user_factory()
    encounter = encounter_factory(owner)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(intruder),
    )

    assert response.status_code == 403, response.text
    assert list(upload_root.rglob("*")) == []


async def test_admin_has_no_access_to_the_upload_route(api, auth_headers, user_factory, encounter_factory, upload_root):
    """`transcripts` là `—` với admin (database_guide.md mục 4) — upload cũng vậy."""
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(clinician)

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(admin),
    )

    assert response.status_code == 403, response.text
    assert list(upload_root.rglob("*")) == []


async def test_upload_requires_authentication(api, user_factory, encounter_factory, upload_root):
    encounter = encounter_factory(user_factory())

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
    )

    assert response.status_code == 401, response.text


async def test_unknown_encounter_is_404(api, auth_headers, user_factory, upload_root):
    clinician = user_factory()

    response = await api.post(
        upload_url(uuid.uuid4()),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 404, response.text


async def test_closed_encounter_rejects_upload(
    api, auth_headers, user_factory, encounter_factory, upload_root, db_session
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    encounter.status = EncounterStatus.CLOSED.value
    db_session.commit()

    response = await api.post(
        upload_url(encounter.id),
        files={"file": ("hoi-thoai.txt", DIALOGUE.encode(), "text/plain")},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 409, response.text
    assert list(upload_root.rglob("*")) == []


async def test_missing_file_field_is_a_validation_error(
    api, auth_headers, user_factory, encounter_factory, upload_root
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(upload_url(encounter.id), headers=await auth_headers(clinician))

    assert response.status_code == 422, response.text
