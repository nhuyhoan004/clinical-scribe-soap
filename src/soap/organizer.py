from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from src.extraction.downstream_projection import FACT_CATEGORY_TO_SOAP_SECTION
from src.extraction.models import ClinicalFact
from src.soap.models import SOAPSectionName, SOAPSubsectionName

SOAP_SUBSECTION_TITLES: dict[SOAPSubsectionName, str] = {
    "chief_complaint": "LÝ DO KHÁM",
    "history_of_present_illness": "BỆNH SỬ",
    "past_medical_history": "TIỀN SỬ",
    "medications": "THUỐC ĐANG DÙNG",
    "allergies": "DỊ ỨNG",
    "social_history": "TIỀN SỬ XÃ HỘI",
    "review_of_systems": "ĐÁNH GIÁ CÁC HỆ THỐNG",
    "vital_signs": "DẤU HIỆU SINH TỒN",
    "physical_exam": "KIỂM TRA THỂ CHẤT",
    "results": "KẾT QUẢ",
    "clinical_assessment": "ĐÁNH GIÁ",
    "treatment": "ĐIỀU TRỊ",
    "additional_testing": "XÉT NGHIỆM BỔ SUNG",
    "follow_up": "THEO DÕI",
    "general": "THÔNG TIN KHÁC",
}

_SUBSECTION_ORDER: dict[SOAPSectionName, tuple[SOAPSubsectionName, ...]] = {
    "subjective": (
        "chief_complaint",
        "history_of_present_illness",
        "past_medical_history",
        "medications",
        "allergies",
        "social_history",
        "review_of_systems",
        "general",
    ),
    "objective": ("vital_signs", "physical_exam", "results", "general"),
    "assessment": ("clinical_assessment", "general"),
    "plan": ("treatment", "additional_testing", "follow_up", "general"),
}

_FOLLOW_UP_RE = re.compile(
    r"\b(?:tai kham|hen|theo doi|quay lai|follow up|followup|"
    r"di kham ngay|can di kham|phai di kham|"
    r"den (?:(?:benh vien|co so y te|phong kham) )?ngay|"
    r"cap cuu|dau hieu (?:bao dong|canh bao)|"
    r"goi (?:bac si|phong kham|cap cuu))\b",
    re.I,
)
_TESTING_RE = re.compile(
    r"\b(?:xet nghiem|chup|x quang|sieu am|ct|mri|noi soi|kiem tra|do lai|tham do)\b",
    re.I,
)


class SOAPOrganizer:
    """Assign every grounded fact to a deterministic subsection.

    The organizer only arranges existing facts. It never creates clinical text,
    changes a SOAP section, or asks the rendering model to infer note structure.
    """

    def organize(self, facts: Sequence[ClinicalFact]) -> dict[str, SOAPSubsectionName]:
        chief_complaint_ids = _select_chief_complaints(facts)
        return {
            fact.fact_id: _subsection_for_fact(
                fact,
                is_selected_chief_complaint=fact.fact_id in chief_complaint_ids,
            )
            for fact in facts
        }


def organize_soap_facts(facts: Sequence[ClinicalFact]) -> dict[str, SOAPSubsectionName]:
    return SOAPOrganizer().organize(facts)


def subsection_rank(section: SOAPSectionName, subsection: SOAPSubsectionName) -> int:
    try:
        return _SUBSECTION_ORDER[section].index(subsection)
    except ValueError:
        return len(_SUBSECTION_ORDER[section])


def _select_chief_complaints(facts: Sequence[ClinicalFact]) -> frozenset[str]:
    explicit = [fact for fact in facts if fact.category == "chief_complaint"]
    if explicit:
        return frozenset(fact.fact_id for fact in explicit)

    candidates = [
        fact
        for fact in facts
        if fact.category == "symptom"
        and fact.assertion in {"present", "uncertain"}
        and fact.temporality in {"current", "unknown"}
    ]
    if not candidates:
        return frozenset()
    primary = min(candidates, key=_source_key)
    # Duplicate projections from the same grounded assertion must stay in one
    # group instead of being split only because one ID was selected as chief.
    return frozenset(fact.fact_id for fact in candidates if fact.text == primary.text)


def _subsection_for_fact(
    fact: ClinicalFact,
    *,
    is_selected_chief_complaint: bool,
) -> SOAPSubsectionName:
    section = FACT_CATEGORY_TO_SOAP_SECTION[fact.category]
    if section == "subjective":
        if fact.category == "chief_complaint" or is_selected_chief_complaint:
            return "chief_complaint"
        if fact.category == "past_medical_history":
            return "past_medical_history"
        if fact.category == "medication":
            return "medications"
        if fact.category == "allergy":
            return "allergies"
        if fact.category == "social_history":
            return "social_history"
        if fact.category == "symptom" and fact.assertion == "negated":
            return "review_of_systems"
        if fact.category in {"symptom", "duration"}:
            return "history_of_present_illness"
        return "general"

    if section == "objective":
        if fact.category == "vital_sign":
            return "vital_signs"
        if fact.category == "physical_exam":
            return "physical_exam"
        if fact.category == "lab_result":
            return "results"
        return "general"

    if section == "assessment":
        return "clinical_assessment"

    folded = _fold(f"{fact.concept} {fact.text}")
    if _FOLLOW_UP_RE.search(folded):
        return "follow_up"
    if fact.category == "investigation" or _TESTING_RE.search(folded):
        return "additional_testing"
    return "treatment"


def _source_key(fact: ClinicalFact) -> tuple[int, int]:
    evidence = min(
        fact.evidence,
        key=lambda item: (
            item.turn_index,
            item.source_span.start if item.source_span is not None else 2**31,
        ),
    )
    return (
        evidence.turn_index,
        evidence.source_span.start if evidence.source_span is not None else 2**31,
    )


def _fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    return " ".join("".join(char for char in normalized if not unicodedata.combining(char)).split())
