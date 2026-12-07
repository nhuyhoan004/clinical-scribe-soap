from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from src.icd.models import ICDWarning, RetrievalHit


@dataclass(frozen=True)
class SafeRetrievalCandidate:
    hit: RetrievalHit
    safety_tier: int
    warnings: tuple[ICDWarning, ...] = ()


@dataclass(frozen=True)
class SafetyResult:
    candidates: list[SafeRetrievalCandidate]
    abstention_reason: str | None = None


def apply_catalog_safety(
    hits: list[RetrievalHit],
    final_top_k: int,
    demographic_sex: Literal["female", "male"] | str | None = None,
) -> SafetyResult:
    if final_top_k < 1:
        raise ValueError("final_top_k must be positive")
    normalized_sex = demographic_sex.casefold() if isinstance(demographic_sex, str) else None
    candidates: list[tuple[int, int, SafeRetrievalCandidate]] = []
    saw_specificity_record = False

    for source_order, hit in enumerate(hits):
        record = hit.record
        if bool(record.mortality_only) or bool(record.not_allowed_as_primary):
            continue
        # Some valid ICD diagnoses are billable at three characters (for example I10).
        # The catalogue flag, not code length alone, determines whether a descendant is required.
        if bool(record.requires_more_specific_code):
            saw_specificity_record = True
            continue

        warnings: list[ICDWarning] = []
        if bool(record.discouraged_as_primary):
            warnings.append(
                ICDWarning(
                    code="discouraged_as_primary",
                    message="Danh mục khuyến cáo không dùng mã này làm chẩn đoán chính.",
                )
            )

        if record.coding_instructions:
            warnings.append(
                ICDWarning(
                    code="coding_instruction_review_required",
                    message=(
                        "Cần kiểm tra hướng dẫn mã hóa bổ sung của catalog: " + " | ".join(record.coding_instructions)
                    ),
                )
            )

        if bool(record.female_specific) or bool(record.male_specific):
            if normalized_sex == "female" and bool(record.male_specific):
                continue
            if normalized_sex == "male" and bool(record.female_specific):
                continue
            warnings.append(
                ICDWarning(
                    code="demographic_confirmation_required",
                    message="Cần xác nhận giới tính chính thức của bệnh nhân trước khi dùng mã đặc hiệu theo giới.",
                )
            )

        tier = 1 if bool(record.discouraged_as_primary) else 0
        candidates.append(
            (
                tier,
                source_order,
                SafeRetrievalCandidate(hit=hit, safety_tier=tier, warnings=tuple(warnings)),
            )
        )

    # A discouraged code remains relevant and is surfaced with a warning. Do not
    # move a semantically unrelated normal code ahead of it solely because of the
    # advisory flag.
    candidates.sort(key=lambda item: (item[1], item[0], item[2].hit.record.code, item[2].hit.record.record_id))
    selected = [candidate for _, _, candidate in candidates[:final_top_k]]
    if selected:
        return SafetyResult(candidates=selected)
    if saw_specificity_record:
        return SafetyResult(candidates=[], abstention_reason="requires_more_specific_code")
    return SafetyResult(candidates=[], abstention_reason="no_safe_candidate")
