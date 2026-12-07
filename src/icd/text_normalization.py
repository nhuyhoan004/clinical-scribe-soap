from __future__ import annotations

import re
import unicodedata


def normalize_whitespace(value: str) -> str:
    return " ".join(str(value).strip().split())


def fold_text(value: str) -> str:
    normalized = unicodedata.normalize("NFD", normalize_whitespace(value).casefold())
    without_marks = "".join(char for char in normalized if unicodedata.category(char) != "Mn")
    without_marks = without_marks.replace("đ", "d")
    return " ".join(re.findall(r"[a-z0-9]+", without_marks))


def text_tokens(value: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(fold_text(value).split()))
