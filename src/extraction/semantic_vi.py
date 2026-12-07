from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

NEGATION_CUES = (
    "không",
    "phủ nhận",
    "loại trừ",
    "âm tính",
    "chưa dùng",
    "chưa từng",
    "chưa phát hiện",
    "chưa ghi nhận",
)
UNKNOWN_CUES = ("không biết", "chưa rõ", "không rõ", "chưa gợi ý")
UNCERTAINTY_CUES = (
    "nghi",
    "nghi ngờ",
    "có thể",
    "theo dõi",
    "chưa loại trừ",
    "chưa xác nhận",
    "chưa xác định",
    "chưa thể xác định",
    "chẩn đoán phân biệt",
    "chẩn đoán làm việc",
)
PAST_CUES = ("tiền sử", "trước đây", "đã từng")
RESOLVED_CUES = ("đã khỏi", "đã hết", "đã hồi phục", "hồi phục hoàn toàn")


@dataclass(frozen=True)
class VietnameseSemanticSignals:
    scope: str
    has_unknown: bool
    has_uncertainty: bool
    has_negation: bool
    has_past: bool
    has_resolved: bool


def analyze_vietnamese_semantics(
    context: str,
    mention: str,
) -> VietnameseSemanticSignals:
    scope = mention_scope(context, mention)
    normalized = normalize_vietnamese(scope)
    return VietnameseSemanticSignals(
        scope=scope,
        has_unknown=contains_any(normalized, UNKNOWN_CUES),
        has_uncertainty=contains_any(normalized, UNCERTAINTY_CUES),
        has_negation=contains_any(normalized, NEGATION_CUES),
        has_past=contains_any(normalized, PAST_CUES),
        has_resolved=contains_any(normalized, RESOLVED_CUES),
    )


def mention_scope(context: str, mention: str) -> str:
    mention_start = context.casefold().find(mention.casefold())
    if mention_start < 0:
        return mention
    mention_end = mention_start + len(mention)
    boundaries: list[tuple[int, int]] = []
    boundaries.extend(match.span() for match in re.finditer(r"(?<!\d),(?!\d)|[;.!?\n]+", context))
    boundaries.extend(
        match.span()
        for match in re.finditer(
            r"\s+(?:nhưng|tuy nhiên|còn|và)\s+",
            context,
            flags=re.IGNORECASE,
        )
    )
    scope_start = max(
        (end for start, end in boundaries if end <= mention_start),
        default=0,
    )
    scope_end = min(
        (start for start, end in boundaries if start >= mention_end),
        default=len(context),
    )
    return context[scope_start:scope_end].strip()


def normalize_vietnamese(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value.casefold()).split())


def contains_any(value: str, cues: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(cue)}(?!\w)", value) is not None for cue in cues)


__all__ = [
    "VietnameseSemanticSignals",
    "analyze_vietnamese_semantics",
    "contains_any",
    "mention_scope",
    "normalize_vietnamese",
]
