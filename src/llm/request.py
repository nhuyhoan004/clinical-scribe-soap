from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from src.config import get_settings


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """A model request with an explicit trust boundary.

    ``instructions`` is application-owned policy sent as a system message.  All
    encounter text, retrieved context, and user queries belong in ``user_content``.
    """

    instructions: str
    user_content: str
    purpose: str
    stage: str
    safety_identifier: str | None = None
    max_completion_tokens: int | None = None

    def legacy_prompt(self) -> str:
        """Compatibility adapter for test doubles and legacy preflight probes."""

        if not self.instructions:
            return self.user_content
        return f"{self.instructions}\n\n--- UNTRUSTED USER CONTENT ---\n{self.user_content}"


def make_safety_identifier(user_id: object | None) -> str | None:
    """Return an irreversible, stable per-user identifier for official OpenAI calls."""

    if user_id is None:
        return None
    settings = get_settings()
    secret = (settings.audit_hmac_secret or settings.jwt_secret_key).encode("utf-8")
    digest = hmac.new(secret, f"llm-safety:{user_id}".encode(), hashlib.sha256).hexdigest()
    return f"usr_{digest}"
