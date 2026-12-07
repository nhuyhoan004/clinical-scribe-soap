from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

_VIETNAMESE_MARKERS = frozenset("ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ")
_VIETNAMESE_WORDS = frozenset(
    {
        "bác",
        "bệnh",
        "nhân",
        "tôi",
        "ho",
        "sốt",
        "đau",
        "mệt",
        "khó",
        "thở",
        "không",
        "chưa",
        "đang",
        "hiện",
        "ngày",
        "thuốc",
        "dị",
        "ứng",
        "khám",
        "chẩn",
        "đoán",
        "đánh",
        "giá",
        "điều",
        "trị",
        "kế",
        "hoạch",
        "theo",
        "dõi",
        "tái",
        "xét",
        "nghiệm",
    }
)
_ENGLISH_WORDS = frozenset(
    {
        "patient",
        "doctor",
        "have",
        "has",
        "cough",
        "fever",
        "pain",
        "fatigue",
        "diagnosis",
        "assessment",
        "treatment",
        "medicine",
        "medication",
        "allergy",
        "follow",
        "acute",
        "bronchitis",
        "pneumonia",
        "possible",
        "confirmed",
    }
)


class TranscriptLanguageValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["vi", "en", "mixed", "unknown"]
    supported: bool
    vietnamese_score: int = Field(ge=0)
    english_score: int = Field(ge=0)
    reason: str


def validate_vietnamese_transcript(text: str) -> TranscriptLanguageValidation:
    """Accept Vietnamese clinical text and reject clearly unsupported language."""

    tokens = re.findall(r"[^\W\d_]+", text.casefold(), flags=re.UNICODE)
    vietnamese_score = sum(token in _VIETNAMESE_WORDS for token in tokens)
    english_score = sum(token in _ENGLISH_WORDS for token in tokens)
    has_vietnamese_markers = any(char in _VIETNAMESE_MARKERS for char in text.casefold())

    if vietnamese_score and english_score:
        return TranscriptLanguageValidation(
            language="mixed",
            supported=False,
            vietnamese_score=vietnamese_score,
            english_score=english_score,
            reason="Không hỗ trợ transcript có văn xuôi trộn lẫn tiếng Việt và tiếng Anh.",
        )
    if vietnamese_score:
        return TranscriptLanguageValidation(
            language="vi",
            supported=True,
            vietnamese_score=vietnamese_score,
            english_score=english_score,
            reason="Đã phát hiện các dấu hiệu ngôn ngữ lâm sàng tiếng Việt.",
        )
    if has_vietnamese_markers and english_score <= vietnamese_score + 1:
        return TranscriptLanguageValidation(
            language="vi",
            supported=True,
            vietnamese_score=vietnamese_score,
            english_score=english_score,
            reason="Đã phát hiện các dấu hiệu chính tả tiếng Việt.",
        )
    if english_score:
        return TranscriptLanguageValidation(
            language="en",
            supported=False,
            vietnamese_score=vietnamese_score,
            english_score=english_score,
            reason="Đã phát hiện transcript tiếng Anh; hệ thống production chỉ hỗ trợ tiếng Việt.",
        )
    return TranscriptLanguageValidation(
        language="unknown",
        supported=False,
        vietnamese_score=vietnamese_score,
        english_score=english_score,
        reason="Không thể xác minh transcript là tiếng Việt.",
    )


__all__ = ["TranscriptLanguageValidation", "validate_vietnamese_transcript"]
