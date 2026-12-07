"""Banner "BẢN NHÁP" (BL-043) — nguồn duy nhất cho câu cảnh báo bản nháp (C1).

Server quyết định trạng thái, frontend chỉ hiển thị. Lý do chọn thiết kế này:
docs/evidence/BL-043.md.
"""

from datetime import datetime

from src.models.database import NoteStatus
from src.models.schemas import NoteBanner, NoteDisclaimerResponse

# Câu chữ bám theo `docs/design/ui-flow-wireframe.md` mục 1, 4.3 và 4.5.
DRAFT_LABEL = "BẢN NHÁP"
DRAFT_HEADLINE = "BẢN NHÁP — cần bác sĩ rà soát trước khi lưu/ký"
DRAFT_DETAIL = "AI tổng hợp từ transcript; không thay thế đánh giá chuyên môn."

APPROVED_LABEL = "ĐÃ KÝ"
APPROVED_HEADLINE = "Note đã được ký duyệt và khoá"
APPROVED_DETAIL = "Chỉnh sửa sau khi ký phải tạo phiên bản/addendum, không ghi đè bản đã ký."


def draft_banner() -> NoteBanner:
    """Banner cho note chưa ký; cũng là mặc định khi không chắc chắn."""
    return NoteBanner(
        state="draft",
        label=DRAFT_LABEL,
        headline=DRAFT_HEADLINE,
        detail=DRAFT_DETAIL,
        severity="warning",
        requires_review=True,
    )


def approved_banner(*, signed_at: datetime | None = None, signed_by_display_name: str | None = None) -> NoteBanner:
    """Banner cho note đã ký hợp lệ."""
    return NoteBanner(
        state="approved",
        label=APPROVED_LABEL,
        headline=APPROVED_HEADLINE,
        detail=APPROVED_DETAIL,
        severity="info",
        requires_review=False,
        signed_at=signed_at,
        signed_by_display_name=signed_by_display_name,
    )


def resolve_note_banner(
    *,
    status: str | None,
    signed_at: datetime | None = None,
    signed_by_display_name: str | None = None,
) -> NoteBanner:
    """Chọn banner theo trạng thái note.

    Fail-closed: chỉ ra "ĐÃ KÝ" khi `approved` VÀ có đủ người ký + thời điểm ký;
    mọi trường hợp khác đều là bản nháp.
    """
    is_signed_off = status == NoteStatus.APPROVED.value and signed_at is not None and signed_by_display_name is not None
    if not is_signed_off:
        return draft_banner()
    return approved_banner(signed_at=signed_at, signed_by_display_name=signed_by_display_name)


def note_disclaimer_catalogue() -> NoteDisclaimerResponse:
    """Cả hai mẫu banner, cho frontend dựng giao diện trên mock SOAP JSON."""
    return NoteDisclaimerResponse(draft=draft_banner(), approved=approved_banner())
