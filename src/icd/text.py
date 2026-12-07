from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from src.icd.guidance import parse_coding_guidance
from src.icd.text_normalization import fold_text, normalize_whitespace, text_tokens

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ALIAS_PATH = PROJECT_ROOT / "config" / "icd10_aliases_vi.json"

_QUERY_PREFIXES = (
    r"bệnh nhân (?:được|đã được) chẩn đoán(?: là)?",
    r"chẩn đoán (?:hiện tại )?(?:là|:)",
    r"xác nhận chẩn đoán(?: hiện tại)?(?: là|:)",
    r"hiện tại là",
    r"assessment(?: là|:)",
)
_GENERIC_QUERY_TOKENS = {
    "benh",
    "cap",
    "dau",
    "duong",
    "loan",
    "man",
    "nhiem",
    "roi",
    "trung",
    "viem",
}


@lru_cache(maxsize=4)
def load_alias_catalog(path: str | Path = DEFAULT_ALIAS_PATH) -> dict[str, dict[str, Any]]:
    alias_path = Path(path)
    if not alias_path.exists():
        return {}
    payload = json.loads(alias_path.read_text(encoding="utf-8"))
    entries = payload.get("entries", []) if isinstance(payload, dict) else []
    catalog: dict[str, dict[str, Any]] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        code = normalize_whitespace(str(item.get("code", ""))).upper()
        canonical = normalize_whitespace(str(item.get("canonical", "")))
        aliases = item.get("aliases", [])
        if not code or not canonical or not isinstance(aliases, list):
            continue
        catalog[code] = {
            "canonical": canonical,
            "aliases": tuple(
                dict.fromkeys(normalize_whitespace(str(alias)) for alias in aliases if normalize_whitespace(str(alias)))
            ),
        }
    return catalog


def aliases_for_code(code: str, parent_code: str | None = None) -> tuple[str, ...]:
    catalog = load_alias_catalog()
    keys = [code.upper()]
    if parent_code:
        keys.append(parent_code.upper())
    elif "." in code:
        keys.append(code.split(".", 1)[0].upper())
    aliases: list[str] = []
    for key in keys:
        entry = catalog.get(key)
        if entry:
            aliases.extend((entry["canonical"], *entry["aliases"]))
    return tuple(dict.fromkeys(aliases))


def canonicalize_query(query: str) -> str:
    clean = normalize_whitespace(query)
    for prefix in _QUERY_PREFIXES:
        clean = re.sub(rf"^\s*(?:{prefix})\s+", "", clean, flags=re.IGNORECASE)
    folded = fold_text(clean)
    for entry in load_alias_catalog().values():
        candidates = (entry["canonical"], *entry["aliases"])
        if folded in {fold_text(candidate) for candidate in candidates}:
            return str(entry["canonical"])
    return clean


def broad_query_reason(query: str) -> str | None:
    tokens = set(text_tokens(query))
    if not tokens:
        return "no_confident_match"
    if tokens == {"viem"} or tokens == {"nhiem", "trung"}:
        return "insufficient_specificity"
    if tokens.issubset(_GENERIC_QUERY_TOKENS):
        return "no_confident_match"
    return None


def derive_retrieval_fields(raw: dict[str, Any]) -> dict[str, Any]:
    code = normalize_whitespace(str(raw.get("code", ""))).upper()
    parent_code = raw.get("parent_code")
    name_vi = normalize_whitespace(str(raw.get("name_vi") or ""))
    name_en = normalize_whitespace(str(raw.get("name_en") or ""))
    group = raw.get("three_character_group") if isinstance(raw.get("three_character_group"), dict) else {}
    block = raw.get("block") if isinstance(raw.get("block"), dict) else {}
    chapter = raw.get("chapter") if isinstance(raw.get("chapter"), dict) else {}
    parent_name_vi = normalize_whitespace(str(raw.get("parent_name_vi") or group.get("name_vi") or ""))
    block_name_vi = normalize_whitespace(str(raw.get("block_name_vi") or block.get("name_vi") or ""))
    chapter_number = normalize_whitespace(str(raw.get("chapter_number") or chapter.get("number") or ""))
    chapter_name_vi = normalize_whitespace(str(raw.get("chapter_name_vi") or chapter.get("name_vi") or ""))
    block_code_range = normalize_whitespace(str(raw.get("block_code_range") or block.get("code_range") or ""))
    explicit_aliases = raw.get("aliases_vi", [])
    aliases = (
        [normalize_whitespace(str(alias)) for alias in explicit_aliases if normalize_whitespace(str(alias))]
        if isinstance(explicit_aliases, list)
        else []
    )
    aliases.extend(aliases_for_code(code, str(parent_code) if parent_code else None))
    aliases = list(dict.fromkeys(alias for alias in aliases if fold_text(alias) != fold_text(name_vi)))

    guidance = parse_coding_guidance(
        raw.get("additional_coding_guidance_vi"),
        raw.get("additional_coding_guidance_en"),
    )
    lexical_parts = [
        code,
        code.replace(".", ""),
        name_vi,
        *aliases,
        name_en,
        *guidance.positive_terms,
    ]
    lexical_text = "\n".join(dict.fromkeys(part for part in lexical_parts if part))
    dense_parts = [f"Chẩn đoán: {name_vi}." if name_vi else f"Mã ICD-10: {code}."]
    if aliases:
        dense_parts.append(f"Tên thường dùng: {', '.join(aliases)}.")
    if parent_name_vi and fold_text(parent_name_vi) != fold_text(name_vi):
        dense_parts.append(f"Nhóm bệnh: {parent_name_vi}.")
    if name_en:
        dense_parts.append(f"Tên tiếng Anh: {name_en}.")
    return {
        "aliases_vi": aliases,
        "parent_name_vi": parent_name_vi,
        "block_name_vi": block_name_vi,
        "chapter_number": chapter_number,
        "chapter_name_vi": chapter_name_vi,
        "block_code_range": block_code_range,
        "positive_guidance_terms": list(guidance.positive_terms),
        "exclusion_terms": list(guidance.exclusion_terms),
        "coding_instructions": list(guidance.coding_instructions),
        "neutral_guidance": list(guidance.neutral_guidance),
        "lexical_text": normalize_whitespace(raw.get("lexical_text") or lexical_text),
        "dense_text": normalize_whitespace(raw.get("dense_text") or " ".join(dense_parts)),
    }
