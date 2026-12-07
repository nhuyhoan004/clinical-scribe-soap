from __future__ import annotations

import re
from dataclasses import dataclass

from src.icd.text_normalization import fold_text, normalize_whitespace


@dataclass(frozen=True)
class GuidanceParts:
    positive_terms: tuple[str, ...] = ()
    exclusion_terms: tuple[str, ...] = ()
    coding_instructions: tuple[str, ...] = ()
    neutral_guidance: tuple[str, ...] = ()


_SECTION_MARKERS = (
    ("exclusion", re.compile(r"^(?:loại trừ|không bao gồm|excl\.?|exclude(?:s|d)?)\s*:?\s*", re.I)),
    ("positive", re.compile(r"^(?:bao gồm|gồm|incl\.?|include(?:s|d)?)\s*:?\s*", re.I)),
)
_INSTRUCTION_CUES = (
    "dung ma bo sung",
    "su dung ma bo sung",
    "ma hoa truoc",
    "ma hoa kem",
    "code first",
    "use additional code",
    "code also",
)


def parse_coding_guidance(*values: str | None) -> GuidanceParts:
    buckets: dict[str, list[str]] = {
        "positive": [],
        "exclusion": [],
        "instruction": [],
        "neutral": [],
    }
    for value in values:
        if not value or not value.strip():
            continue
        _parse_value(value, buckets)
    return GuidanceParts(
        positive_terms=tuple(_dedupe(buckets["positive"])),
        exclusion_terms=tuple(_dedupe(buckets["exclusion"])),
        coding_instructions=tuple(_dedupe(buckets["instruction"])),
        neutral_guidance=tuple(_dedupe(buckets["neutral"])),
    )


def _parse_value(value: str, buckets: dict[str, list[str]]) -> None:
    active_section: str | None = None
    raw_lines = re.split(r"[\r\n]+", value)
    for raw_line in raw_lines:
        line = normalize_whitespace(re.sub(r"^[-+•*]+\s*", "", raw_line))
        if not line:
            continue
        marker_found = False
        for section, marker in _SECTION_MARKERS:
            match = marker.match(line)
            if match:
                active_section = section
                line = normalize_whitespace(line[match.end() :])
                marker_found = True
                break
        if marker_found and not line:
            continue
        folded = fold_text(line)
        if any(cue in folded for cue in _INSTRUCTION_CUES):
            buckets["instruction"].append(line)
        elif active_section is not None:
            buckets[active_section].append(line)
        elif _is_short_related_term(line):
            buckets["positive"].append(line)
        else:
            buckets["neutral"].append(line)


def _is_short_related_term(value: str) -> bool:
    tokens = fold_text(value).split()
    if not tokens or len(tokens) > 12:
        return False
    if any(char in value for char in ".;!?"):
        return False
    return not any(cue in " ".join(tokens) for cue in _INSTRUCTION_CUES)


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        clean = normalize_whitespace(value)
        key = fold_text(clean)
        if clean and key not in seen:
            seen.add(key)
            result.append(clean)
    return result
