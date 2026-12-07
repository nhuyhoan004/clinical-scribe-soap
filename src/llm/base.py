from dataclasses import dataclass
from typing import Protocol


class LLMProviderError(RuntimeError):
    """Unified provider error for gateway retry/fallback."""


@dataclass(frozen=True, slots=True)
class LLMProviderResult:
    """Raw provider response with request-scoped usage metadata."""

    text: str
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    response_model: str | None = None
    finish_reason: str | None = None
    response_id: str | None = None
    refusal_detected: bool | None = None


class LLMProvider(Protocol):
    model: str

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        """Return raw model text."""
