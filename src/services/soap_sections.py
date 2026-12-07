"""Nhãn "Chưa ghi nhận" cho khối SOAP rỗng (BL-041).

Khối rỗng phải được gọi tên, không được để trắng: trong bệnh án, một mục
Objective trống rất dễ bị đọc thành "khám không thấy gì bất thường". Hai điều đó
khác nhau, và chỉ một trong hai là sự thật.

Server quyết định nhãn, frontend chỉ hiển thị — cùng cách BL-043 làm với banner.
"""

from dataclasses import dataclass

UNRECORDED_LABEL = "Chưa ghi nhận"
UNRECORDED_DETAIL = "Transcript không có thông tin cho mục này. Không đồng nghĩa với 'bình thường'."

# Thứ tự S-O-A-P là thứ tự đọc của bệnh án, không phải thứ tự bảng chữ cái.
SOAP_SECTION_ORDER = (
    ("subjective", "S", "Subjective", "Bệnh nhân kể"),
    ("objective", "O", "Objective", "Khám và đo"),
    ("assessment", "A", "Assessment", "Đánh giá"),
    ("plan", "P", "Plan", "Kế hoạch"),
)


@dataclass(frozen=True)
class SoapSectionState:
    key: str
    initial: str
    title: str
    subtitle: str
    content: str | None
    is_recorded: bool
    placeholder: str | None
    placeholder_detail: str | None


def section_is_recorded(content: str | None) -> bool:
    """Chuỗi toàn khoảng trắng cũng là chưa ghi nhận, không phải đã ghi."""
    return bool((content or "").strip())


def resolve_soap_sections(
    *,
    subjective: str | None,
    objective: str | None,
    assessment: str | None,
    plan: str | None,
) -> list[SoapSectionState]:
    """Bốn khối SOAP kèm quyết định hiển thị cho từng khối."""
    values = {"subjective": subjective, "objective": objective, "assessment": assessment, "plan": plan}
    sections = []
    for key, initial, title, subtitle in SOAP_SECTION_ORDER:
        content = values[key]
        recorded = section_is_recorded(content)
        sections.append(
            SoapSectionState(
                key=key,
                initial=initial,
                title=title,
                subtitle=subtitle,
                content=content if recorded else None,
                is_recorded=recorded,
                placeholder=None if recorded else UNRECORDED_LABEL,
                placeholder_detail=None if recorded else UNRECORDED_DETAIL,
            )
        )
    return sections
