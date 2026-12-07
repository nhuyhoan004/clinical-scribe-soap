from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from src.extraction.event_models import ClinicalModifier, ModifierType
from src.extraction.models import SourceSpan

_PATTERNS: Sequence[tuple[ModifierType, re.Pattern[str]]] = (
    (
        "character",
        re.compile(r"(?<!\w)(?:âm ỉ|nhói|bỏng rát|đau quặn|quặn|đè nặng|châm chích)(?!\w)", re.I),
    ),
    (
        "trigger",
        re.compile(
            r"(?<!\w)(?:đói(?:\s+quá)?|vừa\s+ăn\s+xong|sau\s+khi\s+ăn|khi\s+ăn)(?!\w)",
            re.I,
        ),
    ),
    (
        "relieving_factor",
        re.compile(r"(?<!\w)(?:đỡ|giảm|dịu)\s+(?:khi|sau khi)\s+[^,.;!?\n]{1,48}", re.I),
    ),
    (
        "treatment_response",
        re.compile(
            r"(?<!\w)(?:uống|dùng)\s+thuốc\s+(?:xong|sau đó)?\s*(?:thì\s+)?"
            r"(?:khỏi|đỡ|hết|không\s+(?:đỡ|hiệu quả))(?!\w)",
            re.I,
        ),
    ),
)


def extract_clinical_modifiers(
    event_id: str,
    source_text: str,
    *,
    raw_start: int,
) -> list[ClinicalModifier]:
    """Extract a bounded set of exact-span modifiers from a grounded claim."""

    modifiers: list[ClinicalModifier] = []
    seen: set[tuple[str, int, int]] = set()
    for modifier_type, pattern in _PATTERNS:
        for match in pattern.finditer(source_text):
            key = (modifier_type, match.start(), match.end())
            if key in seen:
                continue
            seen.add(key)
            digest = hashlib.sha256(
                f"{event_id}|{modifier_type}|{raw_start + match.start()}|{match.group(0)}".encode()
            ).hexdigest()[:16]
            modifiers.append(
                ClinicalModifier(
                    modifier_id=f"mdf_{digest}",
                    type=modifier_type,
                    raw_value=match.group(0),
                    source_span=SourceSpan(
                        start=raw_start + match.start(),
                        end=raw_start + match.end(),
                    ),
                    normalization_status="success",
                )
            )
    return modifiers


__all__ = ["extract_clinical_modifiers"]
