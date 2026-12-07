"""Luật kiểm tệp và lưu trữ của BL-012 — test thẳng tầng service, không qua HTTP.

Tách khỏi test API vì đây là chỗ dễ sai nhất và cũng là chỗ rẻ nhất để phủ hết:
bảng mã, zip hỏng, path traversal, giới hạn dung lượng.
"""

import hashlib
import uuid
import zipfile
from io import BytesIO
from pathlib import Path

import docx
import pytest

from src.services.transcript_uploads import (
    MAX_UPLOAD_BYTES,
    EmptyContentError,
    FileTooLargeError,
    MalformedFileError,
    UnsupportedFileTypeError,
    detect_file_kind,
    extract_text,
    load_original_file,
    read_within_limit,
    safe_original_filename,
    store_original,
)


def docx_bytes(paragraphs: list[str]) -> bytes:
    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def fake_stream(data: bytes):
    """Giả lập `UploadFile.read(size)`."""
    position = 0

    async def read(size: int) -> bytes:
        nonlocal position
        chunk = data[position : position + size]
        position += len(chunk)
        return chunk

    return read


# ---- Phần mở rộng ------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("hoi-thoai.txt", "txt"),
        ("hoi-thoai.TXT", "txt"),
        ("ghi-chu.md", "md"),
        ("benh-an.docx", "docx"),
        ("nhiều.dấu.chấm.docx", "docx"),
    ],
)
def test_detects_supported_extensions(filename: str, expected: str):
    assert detect_file_kind(filename) == expected


@pytest.mark.parametrize("filename", ["a.pdf", "a.doc", "a.txt.exe", "a", "", None, "a.docx.pdf"])
def test_rejects_unsupported_extensions(filename):
    with pytest.raises(UnsupportedFileTypeError):
        detect_file_kind(filename)


# ---- Làm sạch tên tệp --------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../../etc/passwd.txt", "passwd.txt"),
        ("..\\..\\windows\\system32\\a.txt", "a.txt"),
        ("C:\\Users\\bs\\benh-an.docx", "benh-an.docx"),
        ("/etc/shadow.md", "shadow.md"),
        ("binh-thuong.txt", "binh-thuong.txt"),
        ("co\x00null.txt", "conull.txt"),
        ("..", "khong-ro-ten"),
        (None, "khong-ro-ten"),
    ],
)
def test_original_filename_is_reduced_to_a_bare_name(raw, expected: str):
    assert safe_original_filename(raw) == expected


def test_original_filename_is_capped_for_the_database_column():
    assert len(safe_original_filename("x" * 900 + ".txt")) == 500


# ---- Giới hạn dung lượng -----------------------------------------------------


@pytest.mark.asyncio
async def test_reads_a_file_within_the_limit():
    payload = b"a" * (128 * 1024)
    assert await read_within_limit(fake_stream(payload)) == payload


@pytest.mark.asyncio
async def test_rejects_a_file_over_five_megabytes():
    oversized = b"a" * (MAX_UPLOAD_BYTES + 1)
    with pytest.raises(FileTooLargeError):
        await read_within_limit(fake_stream(oversized))


@pytest.mark.asyncio
async def test_stops_reading_instead_of_buffering_the_whole_oversized_file():
    """Chặn phải xảy ra sau vài khối đầu, không phải sau khi nạp xong tất cả."""
    read_calls = 0
    huge = b"a" * (MAX_UPLOAD_BYTES * 4)
    inner = fake_stream(huge)

    async def counting_read(size: int) -> bytes:
        nonlocal read_calls
        read_calls += 1
        return await inner(size)

    with pytest.raises(FileTooLargeError):
        await read_within_limit(counting_read)

    # 5 MB / 64 KB = 80 khối; nếu đọc hết 20 MB thì phải hơn 320 lượt.
    assert read_calls < 100


# ---- Trích chữ ---------------------------------------------------------------


def test_extracts_utf8_text():
    assert extract_text("Bác sĩ: Chào anh.".encode(), "txt") == "Bác sĩ: Chào anh."


def test_accepts_utf8_with_byte_order_mark():
    assert extract_text("\ufeffBác sĩ: Chào anh.".encode(), "md") == "Bác sĩ: Chào anh."


def test_rejects_text_that_is_not_utf8():
    # Cùng một câu mã hoá bằng Windows-1258 — không giải được bằng UTF-8.
    with pytest.raises(MalformedFileError, match="UTF-8"):
        extract_text("Chào anh".encode("cp1258"), "txt")


def test_rejects_empty_file():
    with pytest.raises(EmptyContentError):
        extract_text(b"", "txt")


def test_docx_paragraphs_become_one_line_each():
    data = docx_bytes(["Bác sĩ: Anh thấy thế nào?", "", "Bệnh nhân: Tôi đau bụng 3 ngày."])

    assert extract_text(data, "docx") == "Bác sĩ: Anh thấy thế nào?\nBệnh nhân: Tôi đau bụng 3 ngày."


def test_docx_with_only_whitespace_paragraphs_extracts_nothing():
    assert extract_text(docx_bytes(["   ", "\t"]), "docx") == ""


def test_rejects_corrupt_docx():
    with pytest.raises(MalformedFileError):
        extract_text(b"khong phai zip", "docx")


def test_rejects_password_protected_docx():
    """Tệp .docx đặt mật khẩu là container OLE/CFB, không phải zip — chặn ở magic bytes."""
    ole_magic = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512

    with pytest.raises(MalformedFileError, match="mật khẩu"):
        extract_text(ole_magic, "docx")


def test_rejects_zip_that_is_not_a_docx():
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "chỉ là một zip thường")

    with pytest.raises(MalformedFileError):
        extract_text(buffer.getvalue(), "docx")


def test_rejects_docx_that_would_inflate_far_beyond_the_limit():
    """Zip bomb: nén rất nhỏ nhưng bung ra rất lớn."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"\0" * (80 * 1024 * 1024))
    payload = buffer.getvalue()
    assert len(payload) < MAX_UPLOAD_BYTES

    with pytest.raises(FileTooLargeError):
        extract_text(payload, "docx")


# ---- Lưu trữ ----------------------------------------------------------------


def test_stores_file_under_a_server_generated_name(tmp_path: Path):
    encounter_id = uuid.uuid4()
    data = b"noi dung goc"

    storage_uri, checksum = store_original(data, encounter_id=encounter_id, kind="txt", base=tmp_path)

    assert storage_uri.startswith(f"{encounter_id}/")
    assert storage_uri.endswith(".txt")
    # Tên do server sinh: không chứa gì của tên người dùng gửi lên.
    assert (tmp_path / storage_uri).read_bytes() == data
    assert checksum == hashlib.sha256(data).hexdigest()


def test_two_uploads_never_overwrite_each_other(tmp_path: Path):
    encounter_id = uuid.uuid4()

    first, _ = store_original(b"lan 1", encounter_id=encounter_id, kind="md", base=tmp_path)
    second, _ = store_original(b"lan 2", encounter_id=encounter_id, kind="md", base=tmp_path)

    assert first != second
    assert (tmp_path / first).read_bytes() == b"lan 1"
    assert (tmp_path / second).read_bytes() == b"lan 2"


def test_nothing_is_written_outside_the_storage_directory(tmp_path: Path):
    """Tên tệp độc hại không tạo được đường đi ra ngoài — nó không tham gia dựng đường dẫn."""
    base = tmp_path / "uploads"
    outside = tmp_path / "outside"
    outside.mkdir()

    storage_uri, _ = store_original(b"x", encounter_id=uuid.uuid4(), kind="txt", base=base)

    written = list(base.rglob("*.txt"))
    assert len(written) == 1
    assert base.resolve() in written[0].resolve().parents
    assert list(outside.iterdir()) == []
    assert ".." not in storage_uri


def test_reads_back_the_original_file_for_comparison(tmp_path: Path):
    class Row:
        storage_uri = ""

    storage_uri, _ = store_original("bản gốc".encode(), encounter_id=uuid.uuid4(), kind="txt", base=tmp_path)
    row = Row()
    row.storage_uri = storage_uri

    assert load_original_file(row, base=tmp_path).decode() == "bản gốc"
