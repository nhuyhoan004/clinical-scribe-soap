"""Curated, session-specific medical vocabulary for Gemini Live ASR."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)
_WHITESPACE = re.compile(r"\s+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SEARCH_SEPARATOR = re.compile(r"[^\w]+", re.UNICODE)


def build_medical_vocabulary(
    *,
    encounter_type: str = "",
    hints: list[str] | tuple[str, ...] = (),
    path: str,
    max_terms: int = 100,
) -> tuple[str, ...]:
    """Select a compact vocabulary instead of sending the whole medical lexicon.

    Common terms are always included. Specialty groups are selected from the
    encounter type and sanitized caller hints. Caller content never becomes an
    instruction: it is only an ASR bias phrase, is length bounded, de-duplicated,
    and capped together with the curated terms.
    """

    safe_hints = tuple(filter(None, (_clean_term(value) for value in hints)))
    context = f" {_searchable(' '.join((encounter_type, *safe_hints)))} "
    data = _load_vocabulary(str(Path(path)))

    selected: list[str] = []
    selected.extend(data.get("common", ()))
    for group in data.get("categories", {}).values():
        triggers = group.get("triggers", ()) if isinstance(group, dict) else ()
        if any(f" {_searchable(str(trigger))} " in context for trigger in triggers if str(trigger).strip()):
            selected.extend(group.get("terms", ()))
    selected.extend(safe_hints)

    result: list[str] = []
    seen: set[str] = set()
    for value in selected:
        term = _clean_term(str(value))
        key = term.casefold()
        if not term or key in seen:
            continue
        result.append(term)
        seen.add(key)
        if len(result) >= max_terms:
            break
    return tuple(result)


@lru_cache(maxsize=8)
def _load_vocabulary(path: str) -> dict:
    try:
        with Path(path).open(encoding="utf-8") as handle:
            value = json.load(handle)
        if isinstance(value, dict):
            return value
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("Realtime STT vocabulary unavailable: %s", type(error).__name__)
    return {"common": [], "categories": {}}


def _clean_term(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = _CONTROL.sub(" ", value)
    value = _WHITESPACE.sub(" ", value).strip(" ,;:")
    # Long free text dilutes phrase biasing and may accidentally turn a whole
    # clinical sentence into token configuration. Medical names fit in 80 chars.
    return value[:80].strip()


def _searchable(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value.casefold())
    ascii_letters = "".join(character for character in normalized if unicodedata.category(character) != "Mn")
    return _WHITESPACE.sub(" ", _SEARCH_SEPARATOR.sub(" ", ascii_letters)).strip()
