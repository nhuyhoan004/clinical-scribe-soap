from __future__ import annotations

import re

from src.extraction.event_models import NormalizedQualifierValue, QualifierType

_NUMBER_WORDS = {
    "một": 1,
    "hai": 2,
    "ba": 3,
    "bốn": 4,
    "tư": 4,
    "năm": 5,
    "sáu": 6,
    "bảy": 7,
    "tám": 8,
    "chín": 9,
    "mười": 10,
}
_TIME_UNITS = {
    "giờ": "hour",
    "ngày": "day",
    "hôm": "day",
    "tuần": "week",
    "tháng": "month",
    "năm": "year",
}
_NUMBER_TOKEN = r"(?:một|hai|ba|bốn|tư|năm|sáu|bảy|tám|chín|mười)"
_NUMBER_EXPRESSION = rf"(?:\d+(?:[.,]\d+)?|{_NUMBER_TOKEN}(?:\s+mươi(?:\s+{_NUMBER_TOKEN})?)?)"
# Vietnamese clinical text writes decimals with a comma (38,2 °C) and thousands
# with a dot (12.000). A separator carrying a digit on both sides belongs to the
# number, so prefix a boundary pattern with this guard to keep it out.
NOT_DECIMAL_SEPARATOR = r"(?!(?<=\d)[.,](?=\d))"
_CANONICAL_UNITS = {
    "miligam": "mg",
    "milli gam": "mg",
    "milligram": "mg",
    "mg": "mg",
    "mililit": "mL",
    "milli lit": "mL",
    "milliliter": "mL",
    "ml": "mL",
    "microgam": "mcg",
    "microgram": "mcg",
    "mcg": "mcg",
    "mm hg": "mmHg",
    "mmhg": "mmHg",
}
_LATERALITY = {
    "trái": "left",
    "phải": "right",
    "hai bên": "bilateral",
    "cả hai bên": "bilateral",
}
_SEVERITY = {
    "nhẹ": "mild",
    "vừa": "moderate",
    "trung bình": "moderate",
    "nặng": "severe",
}

ALLOWED_QUALIFIERS: dict[str, frozenset[QualifierType]] = {
    "symptom": frozenset({"duration", "onset", "severity", "acuity", "body_site", "laterality", "course"}),
    "condition": frozenset({"duration", "onset", "severity", "acuity", "body_site", "laterality", "course"}),
    "observation": frozenset({"value", "unit", "body_site", "laterality"}),
    "medication": frozenset({"dose", "route", "frequency", "duration"}),
    "allergy": frozenset({"severity"}),
    "investigation": frozenset({"body_site", "laterality"}),
    "care_action": frozenset({"followup_interval", "duration", "frequency"}),
    "history": frozenset({"duration", "onset", "course"}),
    "patient_belief": frozenset({"duration", "onset", "severity", "body_site", "laterality"}),
}


def qualifier_type_is_allowed(event_type: str, qualifier_type: QualifierType) -> bool:
    return qualifier_type in ALLOWED_QUALIFIERS.get(event_type, frozenset())


def qualifier_surface_is_valid(
    qualifier_type: QualifierType,
    source_text: str,
    start: int,
    end: int,
) -> bool:
    """Reject lexical matches that are not clinical qualifiers in context."""

    if qualifier_type != "body_site":
        return True
    surface = source_text[start:end].casefold().strip()
    if surface != "đầu":
        return True
    prefix = source_text[:start].casefold()
    suffix = source_text[end:].casefold()
    return not (re.search(r"\b(?:bắt|ban|lần)\s*$", prefix) or re.match(r"^\s+tiên\b", suffix))


def normalize_qualifier(
    qualifier_type: QualifierType,
    raw_value: str,
) -> tuple[NormalizedQualifierValue | None, str]:
    """Normalize only high-confidence forms and otherwise preserve the grounded raw value."""

    folded = " ".join(raw_value.casefold().split())
    if qualifier_type in {"duration", "followup_interval"}:
        normalized = _normalize_time_expression(folded)
    elif qualifier_type in {"value", "dose"}:
        normalized = _normalize_measurement(folded)
    elif qualifier_type == "laterality":
        value = _LATERALITY.get(folded)
        normalized = NormalizedQualifierValue(value=value) if value else None
    elif qualifier_type == "severity":
        normalized = _normalize_severity(folded)
    elif qualifier_type == "acuity":
        normalized = _normalize_acuity(folded)
    elif qualifier_type == "frequency":
        normalized = _normalize_frequency(folded)
    elif qualifier_type == "unit":
        normalized = NormalizedQualifierValue(value=_CANONICAL_UNITS.get(folded, raw_value.strip()))
    elif qualifier_type in {"body_site", "route", "course", "onset"}:
        normalized = NormalizedQualifierValue(value=raw_value.strip())
    else:
        normalized = None
    return normalized, "success" if normalized is not None else "unsupported"


def _normalize_time_expression(text: str) -> NormalizedQualifierValue | None:
    match = re.search(
        rf"(?P<number>{_NUMBER_EXPRESSION})\s*(?P<unit>giờ|ngày|hôm|tuần|tháng|năm)\b",
        text,
    )
    if not match:
        return None
    raw_number = match.group("number")
    parsed_words = _parse_number_words(raw_number)
    if parsed_words is not None:
        value: int | float = parsed_words
    else:
        numeric = float(raw_number.replace(",", "."))
        value = int(numeric) if numeric.is_integer() else numeric
    return NormalizedQualifierValue(value=value, unit=_TIME_UNITS[match.group("unit")])


def _normalize_measurement(text: str) -> NormalizedQualifierValue | None:
    match = re.search(
        rf"(?P<value>{_NUMBER_EXPRESSION})\s*(?P<unit>[^\d].*)?$",
        text,
    )
    if not match:
        return None
    raw_value = match.group("value")
    parsed_words = _parse_number_words(raw_value)
    if parsed_words is not None:
        value: int | float = parsed_words
    else:
        numeric = float(raw_value.replace(",", "."))
        value = int(numeric) if numeric.is_integer() else numeric
    unit = match.group("unit")
    normalized_unit = _CANONICAL_UNITS.get(unit.strip(), unit.strip()) if unit else None
    return NormalizedQualifierValue(value=value, unit=normalized_unit)


def _normalize_frequency(text: str) -> NormalizedQualifierValue | None:
    match = re.search(
        rf"(?P<value>{_NUMBER_EXPRESSION})\s+lần"
        r"(?:\s+(?:mỗi|một)\s+)?(?P<period>ngày|tuần|tháng)?",
        text,
    )
    if not match:
        return NormalizedQualifierValue(value=text)
    raw_value = match.group("value")
    value = _parse_number_words(raw_value)
    if value is None:
        value = int(raw_value) if raw_value.isdigit() else raw_value
    period = match.group("period")
    return NormalizedQualifierValue(value=value, unit=f"times_per_{_TIME_UNITS[period]}" if period else "times")


def _parse_number_words(text: str) -> int | None:
    tokens = text.split()
    if len(tokens) == 1:
        return _NUMBER_WORDS.get(tokens[0])
    if len(tokens) == 2 and tokens[1] == "mươi":
        tens = _NUMBER_WORDS.get(tokens[0])
        return tens * 10 if tens is not None else None
    if len(tokens) == 3 and tokens[1] == "mươi":
        tens = _NUMBER_WORDS.get(tokens[0])
        unit = _NUMBER_WORDS.get(tokens[2])
        return tens * 10 + unit if tens is not None and unit is not None else None
    return None


def _normalize_severity(text: str) -> NormalizedQualifierValue | None:
    if text in _SEVERITY:
        return NormalizedQualifierValue(value=_SEVERITY[text])
    match = re.search(r"(?P<value>\d+(?:[.,]\d+)?)\s*/\s*(?P<scale>10)", text)
    if not match:
        return None
    return NormalizedQualifierValue(
        value=float(match.group("value").replace(",", ".")),
        unit="score_of_10",
    )


def _normalize_acuity(text: str) -> NormalizedQualifierValue | None:
    values = {
        "cấp": "acute",
        "cấp tính": "acute",
        "mạn": "chronic",
        "mạn tính": "chronic",
        "bán cấp": "subacute",
    }
    value = values.get(text)
    return NormalizedQualifierValue(value=value) if value else None


__all__ = [
    "ALLOWED_QUALIFIERS",
    "normalize_qualifier",
    "qualifier_surface_is_valid",
    "qualifier_type_is_allowed",
]
