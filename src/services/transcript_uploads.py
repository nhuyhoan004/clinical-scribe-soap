"""Nhận transcript dưới dạng tệp và giữ lại bản gốc để đối chiếu (BL-012).

Không phụ thuộc FastAPI: route truyền vào hàm đọc và các byte đã đọc, còn tầng này
chỉ biết về byte, đĩa và CSDL. Nhờ vậy toàn bộ luật kiểm tra test được trực tiếp,
không cần dựng HTTP request.

Thứ tự kiểm tra được chọn để việc rẻ nhất chặn trước việc đắt nhất, và để không
bao giờ ghi xuống đĩa một tệp mà sau đó bị từ chối:

    phần mở rộng -> giới hạn 5 MB -> tệp rỗng -> magic bytes -> trích chữ
    -> nội dung rỗng -> giới hạn ký tự -> ghi đĩa -> ghi CSDL
"""

import hashlib
import re
import unicodedata
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from io import BytesIO
from pathlib import Path, PurePosixPath

import docx
from docx.opc.exceptions import OpcError
from sqlalchemy.orm import Session

from src.config import get_settings
from src.models.database import Encounter, Transcript, TranscriptUpload, User
from src.services.transcripts import MAX_TRANSCRIPT_CHARS, UPLOAD_SOURCE, create_transcript

# AC của ticket: tối đa 5 MB.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024

# Đọc theo khối để một tệp khổng lồ bị chặn sau ~64 KB đầu tiên chứ không phải sau
# khi đã nằm hết trong RAM.
READ_CHUNK_BYTES = 64 * 1024

# Chặn zip bomb: một .docx 5 MB vẫn có thể bung ra hàng GB XML, và python-docx đọc
# XML vào bộ nhớ trước khi ta kịp kiểm số ký tự. Ngưỡng này là tổng kích thước đã
# giải nén khai báo trong zip directory, đọc được mà không phải giải nén thật.
MAX_DOCX_UNCOMPRESSED_BYTES = 40 * 1024 * 1024

# Phần mở rộng quyết định bộ đọc. MIME do trình duyệt khai chỉ được lưu lại để
# điều tra, KHÔNG được dùng để chọn parser — client nào cũng khai được tuỳ ý.
#
# CHỈ tệp chữ. Ghi âm đi đường khác hẳn: bảng `recordings` + `src/services/
# recordings.py` (BL-013) — xem docstring của `TranscriptUpload` bên dưới về lý
# do không dùng chung bảng/module này cho audio.
SUPPORTED_EXTENSIONS: dict[str, str] = {".txt": "txt", ".md": "md", ".docx": "docx"}

# .docx là một zip OOXML. Tệp có mật khẩu là container OLE/CFB nên không khớp,
# và đó là cách nhận ra nó trước khi python-docx phải đoán.
ZIP_MAGIC = b"PK\x03\x04"

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class UploadRejectedError(Exception):
    """Tệp không dùng được, kèm câu giải thích hiện thẳng cho bác sĩ.

    Mang theo `http_status` để route khỏi phải dịch lại từng loại lỗi. Đây là một
    con số, không phải phụ thuộc vào framework.
    """

    http_status = 422

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class UnsupportedFileTypeError(UploadRejectedError):
    http_status = 415


class FileTooLargeError(UploadRejectedError):
    http_status = 413


class MalformedFileError(UploadRejectedError):
    pass


class EmptyContentError(UploadRejectedError):
    pass


class ContentTooLongError(UploadRejectedError):
    pass


class StorageUnavailableError(UploadRejectedError):
    """Không ghi được xuống thư mục lưu trữ — lỗi vận hành, không phải lỗi của bác sĩ."""

    http_status = 503


def upload_dir() -> Path:
    return Path(get_settings().transcript_upload_dir)


def detect_file_kind(filename: str | None) -> str:
    """`txt` | `md` | `docx` suy từ phần mở rộng, hoặc 415."""
    suffix = PurePosixPath(safe_original_filename(filename)).suffix.lower()
    kind = SUPPORTED_EXTENSIONS.get(suffix)
    if kind is None:
        allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        shown = suffix or "không rõ"
        raise UnsupportedFileTypeError(f"Chỉ nhận tệp {allowed}. Tệp gửi lên có phần mở rộng “{shown}”.")
    return kind


def safe_original_filename(filename: str | None) -> str:
    """Tên tệp đã làm sạch, chỉ để HIỂN THỊ và lưu vào metadata.

    Không bao giờ dùng chuỗi này để dựng đường dẫn (xem `_storage_path`), nhưng vẫn
    phải làm sạch: nó được lưu vào CSDL và hiện lại trên giao diện, nên bỏ hết phần
    thư mục (`../`, `C:\\...`) và ký tự điều khiển.
    """
    raw = (filename or "").strip()
    # Cắt theo cả hai loại dấu phân cách: client Windows gửi "C:\\tmp\\a.docx".
    base = re.split(r"[\\/]", raw)[-1]
    base = unicodedata.normalize("NFC", _CONTROL_CHARS.sub("", base)).strip()
    # "..", "." không phải tên tệp; loại luôn để không có gì lạ nằm trong CSDL.
    if base in {"", ".", ".."}:
        return "khong-ro-ten"
    return base[:500]


async def read_within_limit(
    read: Callable[[int], Awaitable[bytes]],
    *,
    limit: int = MAX_UPLOAD_BYTES,
) -> bytes:
    """Đọc hết luồng upload nhưng dừng ngay khi vượt `limit`.

    Nhận thẳng hàm `read` (chính là `UploadFile.read`) để tầng này không cần biết
    tới FastAPI, và để test bơm vào một luồng giả dễ dàng.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await read(READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            megabytes = limit / (1024 * 1024)
            raise FileTooLargeError(f"Tệp vượt giới hạn {megabytes:.0f} MB.")
        chunks.append(chunk)
    return b"".join(chunks)


def extract_text(data: bytes, kind: str) -> str:
    """Chữ thuần từ tệp. Không chạy macro, không render HTML, không mở embedded object."""
    if not data:
        raise EmptyContentError("Tệp rỗng.")
    if kind == "docx":
        return _extract_docx_text(data)
    return _decode_utf8(data)


def _decode_utf8(data: bytes) -> str:
    """.txt/.md phải là UTF-8.

    Cố tình KHÔNG đoán bảng mã khác: đoán sai trên bệnh án nghĩa là làm sai lệch
    tên thuốc và liều lượng một cách âm thầm, trong khi báo lỗi thì bác sĩ chỉ cần
    lưu lại tệp dưới dạng UTF-8. `utf-8-sig` để tệp do Notepad/Excel xuất ra (có
    BOM) vẫn vào được — BOM không phải lỗi bảng mã.
    """
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise MalformedFileError(
            "Tệp không phải UTF-8 nên không đọc được. Mở tệp và lưu lại với bảng mã UTF-8 rồi thử lại."
        ) from error


def _extract_docx_text(data: bytes) -> str:
    """Đoạn văn trong .docx, mỗi đoạn một dòng.

    Chỉ lấy `paragraphs`: chữ trong bảng, header/footer, text box và ghi chú KHÔNG
    được lấy — xem mục hạn chế ở docs/evidence/BL-012.md. Tệp chỉ có bảng sẽ ra
    rỗng và bị từ chối rõ ràng chứ không âm thầm lưu một transcript thiếu.
    """
    if not data.startswith(ZIP_MAGIC):
        raise MalformedFileError("Tệp .docx không đọc được: hỏng, đang đặt mật khẩu, hoặc thực chất không phải .docx.")

    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            uncompressed = sum(item.file_size for item in archive.infolist())
    except zipfile.BadZipFile as error:
        raise MalformedFileError("Tệp .docx bị hỏng, không giải nén được.") from error

    if uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
        raise FileTooLargeError("Nội dung bên trong tệp .docx quá lớn sau khi giải nén.")

    try:
        document = docx.Document(BytesIO(data))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
    except (OpcError, KeyError, ValueError, zipfile.BadZipFile) as error:
        # python-docx ném OpcError/PackageNotFoundError cho tệp không đúng cấu trúc
        # OOXML, và KeyError khi thiếu part bắt buộc. Gộp về một câu để không phơi
        # thông điệp nội bộ của thư viện ra giao diện.
        raise MalformedFileError("Tệp .docx không đọc được: hỏng, đang đặt mật khẩu, hoặc sai định dạng.") from error

    return "\n".join(paragraph.strip() for paragraph in paragraphs if paragraph.strip())


def _storage_path(base: Path, encounter_id: uuid.UUID, kind: str) -> tuple[Path, str]:
    """Đường dẫn do server sinh + `storage_uri` tương đối để lưu vào CSDL.

    Tên tệp là UUID mới, phần mở rộng lấy từ `kind` đã kiểm — không một byte nào của
    tên người dùng gửi lên đi vào đường dẫn, nên không có đường cho `../`.
    """
    relative = PurePosixPath(str(encounter_id)) / f"{uuid.uuid4().hex}.{kind}"
    absolute = base / relative
    _assert_inside(base, absolute)
    return absolute, str(relative)


def _assert_inside(base: Path, candidate: Path) -> Path:
    """Chốt chặn cuối: đường dẫn phải nằm trong thư mục lưu trữ.

    Đường dẫn đã do server sinh nên điều này luôn đúng; giữ lại vì nó cũng bảo vệ
    `load_original_file` khi `storage_uri` trong CSDL bị sửa bằng tay.
    """
    base_resolved = base.resolve()
    candidate_resolved = (base_resolved / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
    if base_resolved != candidate_resolved and base_resolved not in candidate_resolved.parents:
        raise StorageUnavailableError("Đường dẫn lưu trữ không hợp lệ.")
    return candidate_resolved


def store_original(data: bytes, *, encounter_id: uuid.UUID, kind: str, base: Path | None = None) -> tuple[str, str]:
    """Ghi tệp gốc xuống đĩa. Trả về `(storage_uri, checksum_sha256)`."""
    base = base or upload_dir()
    absolute, relative = _storage_path(base, encounter_id, kind)
    try:
        absolute.parent.mkdir(parents=True, exist_ok=True)
        # "xb": không bao giờ ghi đè một tệp đã có. Tên là UUID nên trùng là dấu
        # hiệu có gì đó rất sai, và im lặng ghi đè lên bằng chứng cũ là tệ nhất.
        with absolute.open("xb") as handle:
            handle.write(data)
    except OSError as error:
        raise StorageUnavailableError(
            f"Không ghi được tệp vào thư mục lưu trữ ({base}). Kiểm tra volume và quyền ghi."
        ) from error
    return relative, hashlib.sha256(data).hexdigest()


def load_original_file(upload: TranscriptUpload, *, base: Path | None = None) -> bytes:
    """Đọc lại tệp gốc để đối chiếu.

    CHƯA có route nào gọi hàm này — cố ý. Tệp gốc là PHI, nên khi cần phơi ra thì
    phải là `GET /transcripts/{id}/original` với đúng `get_accessible_transcript`
    (clinician-only, chặn cả admin) và `Content-Disposition: attachment` để trình
    duyệt không tự mở nội dung trong tab. Xem docs/evidence/BL-012.md.
    """
    base = base or upload_dir()
    path = _assert_inside(base, Path(upload.storage_uri))
    try:
        return path.read_bytes()
    except OSError as error:
        raise StorageUnavailableError("Không đọc được tệp gốc đã lưu.") from error


def create_uploaded_transcript(
    session: Session,
    *,
    encounter: Encounter,
    uploader: User,
    filename: str | None,
    declared_mime_type: str | None,
    data: bytes,
    base: Path | None = None,
) -> tuple[Transcript, TranscriptUpload]:
    """Kiểm tệp, trích chữ, lưu transcript và giữ lại bản gốc.

    KHÔNG chạy agent: bác sĩ phải rà soát nội dung trước đã (AC của ticket).
    """
    kind = detect_file_kind(filename)
    text = extract_text(data, kind)

    if not text.strip():
        raise EmptyContentError("Tệp không có nội dung chữ nào để lưu.")
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise ContentTooLongError(
            f"Nội dung trích ra dài {len(text)} ký tự, vượt giới hạn {MAX_TRANSCRIPT_CHARS} ký tự của transcript."
        )

    transcript = create_transcript(session, encounter_id=encounter.id, raw_content=text, source=UPLOAD_SOURCE)
    # flush để có `transcript.id` cho FK ghép của bảng upload.
    session.flush()

    storage_uri, checksum = store_original(data, encounter_id=encounter.id, kind=kind, base=base)

    upload = TranscriptUpload(
        transcript_id=transcript.id,
        encounter_id=encounter.id,
        uploaded_by_user_id=uploader.id,
        storage_uri=storage_uri,
        original_filename=safe_original_filename(filename),
        file_kind=kind,
        declared_mime_type=(declared_mime_type or None),
        size_bytes=len(data),
        checksum_sha256=checksum,
    )
    session.add(upload)
    try:
        session.flush()
    except Exception:
        # Ghi CSDL thất bại sau khi tệp đã xuống đĩa thì dọn tệp đó đi, đừng để lại
        # rác không ai tham chiếu tới.
        _remove_quietly(storage_uri, base or upload_dir())
        raise

    return transcript, upload


def _remove_quietly(storage_uri: str, base: Path) -> None:
    try:
        (base / storage_uri).unlink(missing_ok=True)
    except OSError:
        # Dọn dẹp là việc phụ; không được che mất lỗi thật đang lan lên trên.
        pass
