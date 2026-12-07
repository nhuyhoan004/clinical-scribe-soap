from __future__ import annotations

from dataclasses import dataclass

from src.icd.models import ICDRecord
from src.icd.text_normalization import fold_text, normalize_whitespace

CANONICAL_VIEW = 0
ALIAS_VIEW = 1
HIERARCHY_VIEW = 2
GUIDANCE_VIEW = 3
DENSE_VIEW_SCHEMA_VERSION = "icd-multiview-v1"


@dataclass(frozen=True)
class ICDDenseView:
    view_type_id: int
    name: str
    text: str
    weight: float = 1.0


def derive_dense_views(record: ICDRecord) -> tuple[ICDDenseView, ...]:
    candidates = [
        ICDDenseView(
            CANONICAL_VIEW,
            "canonical",
            _join(
                f"Mã ICD-10: {record.code}.",
                f"Chẩn đoán: {record.name_vi}.",
                f"Tên tiếng Anh: {record.name_en}." if record.name_en else "",
            ),
        ),
    ]
    if record.aliases_vi:
        candidates.append(
            ICDDenseView(
                ALIAS_VIEW,
                "alias",
                _join(
                    f"Chẩn đoán: {record.name_vi}.",
                    f"Tên thường dùng: {', '.join(record.aliases_vi)}.",
                ),
            )
        )
    hierarchy_parts = [f"Chẩn đoán: {record.name_vi}."]
    if record.parent_name_vi and fold_text(record.parent_name_vi) != fold_text(record.name_vi):
        hierarchy_parts.append(f"Nhóm bệnh: {record.parent_name_vi}.")
    if record.block_name_vi and all(
        fold_text(record.block_name_vi) != fold_text(value) for value in (record.name_vi, record.parent_name_vi)
    ):
        hierarchy_parts.append(f"Khối bệnh: {record.block_name_vi}.")
    if len(hierarchy_parts) > 1:
        candidates.append(ICDDenseView(HIERARCHY_VIEW, "hierarchy", _join(*hierarchy_parts), 0.9))
    if record.positive_guidance_terms:
        candidates.append(
            ICDDenseView(
                GUIDANCE_VIEW,
                "guidance",
                _join(
                    f"Chẩn đoán: {record.name_vi}.",
                    f"Bao gồm hoặc tên liên quan: {', '.join(record.positive_guidance_terms)}.",
                ),
            )
        )
    return tuple(_dedupe_views(candidates))


def _join(*parts: str) -> str:
    return normalize_whitespace(" ".join(part for part in parts if part))


def _dedupe_views(views: list[ICDDenseView]) -> list[ICDDenseView]:
    result: list[ICDDenseView] = []
    seen: set[str] = set()
    for view in views:
        key = fold_text(view.text)
        if key and key not in seen:
            seen.add(key)
            result.append(view)
    return result
