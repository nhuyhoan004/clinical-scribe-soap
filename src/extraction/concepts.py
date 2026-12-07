from __future__ import annotations

import re
import unicodedata

from src.extraction.event_models import EventType
from src.extraction.qualifiers import qualifier_surface_is_valid

_LEADING_SUBJECT_RE = re.compile(r"^(?:(?:bệnh nhân|người bệnh|bạn|tôi|em|anh|chị)\s+)+", re.IGNORECASE)
_PROVENANCE_RE = re.compile(
    r"^(?:khám\s+(?:ghi nhận|thấy)|bác sĩ\s+(?:ghi nhận|đánh giá|dự kiến)|"
    r"theo\s+(?:bệnh nhân|người bệnh)\s+(?:cho biết|kể|báo cáo))\s*[:,-]?\s*",
    re.IGNORECASE,
)
_POSSESSIVE_RE = re.compile(r"\s+của\s+(?:bạn|bệnh nhân|người bệnh)\b", re.IGNORECASE)
_POLARITY_SCAFFOLD_RE = re.compile(
    r"^(?:(?:không|chưa|chẳng|có thể|nghi(?: ngờ)?)\s+)+",
    re.IGNORECASE,
)
_MEDICATION_SCAFFOLD_RE = re.compile(
    r"^(?:(?:được\s+)?(?:tiếp tục\s+)?(?:sử dụng|dùng|kê(?:\s+đơn)?|cho dùng|"
    r"bắt đầu dùng|đang dùng|uống|tiêm|bôi|hít|liều)\s+)+",
    re.IGNORECASE,
)
_MEDICATION_DETAIL_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|g|ml|miligam|microgam|mililit)\b|"
    r"\b(?:(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|\d+)\s+lần"
    r"(?:\s*/\s*(?:ngày|tuần|tháng)|\s+(?:mỗi|một)\s+(?:ngày|tuần|tháng))?"
    r"|mỗi ngày|hàng ngày|khi cần)\b",
    re.IGNORECASE,
)
_CONDITION_SUFFIX_RE = re.compile(
    r"\s+(?:(?:mới\s+)?được\s+(?:chẩn đoán|xác định)|mới\s+(?:chẩn đoán|xác định))$",
    re.IGNORECASE,
)
_CONDITION_STATUS_SUFFIX_RE = re.compile(
    r"\s+(?:không ổn định|ổn định|chưa kiểm soát|kiểm soát (?:tốt|kém))$",
    re.IGNORECASE,
)
_ASSESSMENT_SCAFFOLD_RE = re.compile(
    r"^(?:(?:tôi|bác sĩ)\s+)?(?:xác nhận\s+)?(?:đánh giá(?:\s+hiện tại)?|"
    r"chẩn đoán(?:\s+làm việc|\s+phân biệt)?(?:\s+hiện tại)?)\s*(?:là\s+)?",
    re.IGNORECASE,
)
_INVESTIGATION_SCAFFOLD_RE = re.compile(r"^(?:(?:sẽ|dự kiến|kế hoạch|chỉ định|cho bệnh nhân)\s+)+", re.IGNORECASE)
_CARE_ACTION_SCAFFOLD_RE = re.compile(
    r"^(?:(?:sẽ|dự kiến|muốn|khuyên|khuyến nghị|cho)\s+)?"
    r"(?:bệnh nhân|bạn)\s+(?:thực hiện\s+)?|^(?:đặt|thực hiện|tiến hành)\s+",
    re.IGNORECASE,
)
_CARE_ACTION_QUALIFIER_SUFFIX_RE = re.compile(
    r"\s+(?:(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|\d+(?:[.,]\d+)?)\s+"
    r"lần(?:\s*/\s*(?:ngày|tuần|tháng)|\s+(?:mỗi|một)\s+(?:ngày|tuần|tháng))?"
    r"|(?:mỗi|hàng)\s+ngày|khi cần|sau\s+\d+\s+(?:ngày|tuần|tháng)|"
    r"trong\s+\d+\s+(?:phút|giờ|ngày|tuần|tháng)).*$",
    re.IGNORECASE,
)
_OBSERVATION_GRADE_SUFFIX_RE = re.compile(
    r"\s+(?:độ|mức)\s+\d+(?:\s*/\s*\d+|\s+trên\s+\d+)?$",
    re.IGNORECASE,
)
_SYMPTOM_CHARACTER_RE = re.compile(
    r"\b(?:âm\s*ỉ|nhói|bỏng\s*rát|buốt|quặn|đè\s+nặng|tức|châm\s+chích|"
    r"dữ\s+dội|throbbing|sharp|dull|burning)\b",
    re.IGNORECASE,
)
_SYMPTOM_DETAIL_RE = re.compile(
    r"\b(?:(?:khoảng\s+)?(?:\d+(?:[.,]\d+)?|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)"
    r"(?:\s*(?:-|đến|tới)\s*(?:\d+(?:[.,]\d+)?|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười))?"
    r"\s+(?:giờ|ngày|tuần|tháng|năm)|nhẹ|vừa|trung bình|nặng|dữ dội|"
    r"\d+(?:[.,]\d+)?\s*/\s*10)\b",
    re.IGNORECASE,
)
_GENERIC_SYMPTOM_RE = re.compile(
    r"^(?:bị\s+)?(?:đau|sưng|tê|ngứa|phát ban|vết thương|vết loét)$",
    re.IGNORECASE,
)
_ANATOMY_RE = re.compile(
    r"\b(?:bụng(?:\s+(?:trên|dưới))?|thượng vị|khuỷu tay|cánh tay|cẳng tay|cổ tay|"
    r"bàn tay|ngón tay|đầu gối|cẳng chân|cổ chân|bàn chân|ngón chân|ngực|lưng|đầu|"
    r"mặt|mắt|tai|mũi|họng|cổ|vai|hông|đùi|chân)"
    r"(?:\s+(?:bên\s+)?(?:trái|phải))?\b",
    re.IGNORECASE,
)


def enrich_concept_from_claim(text: str, claim: str, event_type: EventType | str) -> str:
    """Add only code-grounded anatomy omitted from a generic symptom concept."""

    concept = canonicalize_concept(text, event_type)
    if event_type != "symptom" or _GENERIC_SYMPTOM_RE.fullmatch(concept) is None:
        return concept
    normalized_claim = unicodedata.normalize("NFC", str(claim or ""))
    site = next(
        (
            match
            for match in _ANATOMY_RE.finditer(normalized_claim)
            if qualifier_surface_is_valid("body_site", normalized_claim, match.start(), match.end())
        ),
        None,
    )
    if site is None:
        return concept
    return f"{concept} {site.group(0)}"


def canonicalize_concept(text: str, event_type: EventType | str) -> str:
    """Return a conservative clinical core without inventing specificity.

    The function intentionally removes only stable documentation scaffolding.
    In particular, an investigation such as ``kiểm tra dị ứng`` is never
    expanded to a more specific test.
    """

    value = unicodedata.normalize("NFC", str(text or "")).strip()
    value = re.sub(r"\s+", " ", value).strip(" \t\r\n,;:.!?")
    previous = None
    while value and value != previous:
        previous = value
        value = _PROVENANCE_RE.sub("", value).strip()
        value = _LEADING_SUBJECT_RE.sub("", value).strip()
    value = _POSSESSIVE_RE.sub("", value)
    value = _POLARITY_SCAFFOLD_RE.sub("", value)

    if event_type == "medication":
        value = _MEDICATION_SCAFFOLD_RE.sub("", value)
        value = _MEDICATION_DETAIL_RE.sub(" ", value)
    elif event_type == "symptom":
        # The model is asked to keep an exact symptom+site quote. Character is
        # code-owned metadata, so remove only this bounded vocabulary while
        # preserving body site and laterality in the canonical concept.
        value = _SYMPTOM_CHARACTER_RE.sub(" ", value)
        value = _SYMPTOM_DETAIL_RE.sub(" ", value)
    elif event_type == "condition":
        value = _ASSESSMENT_SCAFFOLD_RE.sub("", value)
        value = re.sub(r"^bệnh\s+", "", value, flags=re.IGNORECASE)
        value = _CONDITION_SUFFIX_RE.sub("", value)
        value = _CONDITION_STATUS_SUFFIX_RE.sub("", value)
    elif event_type == "observation":
        value = _OBSERVATION_GRADE_SUFFIX_RE.sub("", value)
    elif event_type == "investigation":
        value = _INVESTIGATION_SCAFFOLD_RE.sub("", value)
    elif event_type == "care_action":
        value = _CARE_ACTION_SCAFFOLD_RE.sub("", value)
        value = _CARE_ACTION_QUALIFIER_SUFFIX_RE.sub("", value)

    return re.sub(r"\s+", " ", value).strip(" \t\r\n,;:.!?")


__all__ = ["canonicalize_concept", "enrich_concept_from_claim"]
