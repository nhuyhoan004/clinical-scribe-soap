import asyncio
import inspect
import json
from collections.abc import Callable
from time import perf_counter
from typing import Any, TypeVar
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from src.config import get_settings
from src.llm.base import LLMProvider, LLMProviderError, LLMProviderResult
from src.llm.config_file import load_llm_config
from src.llm.factory import get_llm_provider
from src.llm.request import LLMRequest
from src.llm.usage import DailyUsageLogger

T = TypeVar("T", bound=BaseModel)


def _thinking_kwargs(call: Callable[..., Any], budget: int | None) -> dict[str, int]:
    """Pass a Gemini thinking budget only to providers that support it."""
    if budget is None:
        return {}
    try:
        parameters = inspect.signature(call).parameters
    except (TypeError, ValueError):
        return {}
    accepts_kwargs = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values())
    return {"thinking_budget": budget} if "thinking_budget" in parameters or accepts_kwargs else {}


def _deadline_expired(deadline_monotonic: float | None) -> bool:
    return deadline_monotonic is not None and perf_counter() >= deadline_monotonic


def _bounded_timeout(configured_timeout: float, deadline_monotonic: float | None) -> float:
    if deadline_monotonic is None:
        return configured_timeout
    return min(configured_timeout, max(0.0, deadline_monotonic - perf_counter()))


class LLMGateway:
    def __init__(
        self,
        provider: LLMProvider | None = None,
        retries: int | None = None,
        timeout_seconds: float | None = None,
        fallback_provider: LLMProvider | None = None,
        usage_logger: DailyUsageLogger | None = None,
        backoff_seconds: float = 1.0,
        allow_fallback_provider: bool = True,
    ):
        settings = get_settings()
        config = load_llm_config(settings.llm_config_path)
        self.settings = settings
        self.provider = provider or get_llm_provider()
        self.retries = int(config.get("retries", settings.llm_retries)) if retries is None else retries
        configured_timeout = config.get(
            "timeout_seconds",
            settings.llm_timeout_seconds,
        )
        self.timeout_by_schema: dict[str, float] = {}
        if timeout_seconds is not None:
            self.timeout_seconds = timeout_seconds
        elif isinstance(configured_timeout, dict):
            self.timeout_seconds = float(configured_timeout.get("default", settings.llm_timeout_seconds))
            self.timeout_by_schema = {
                str(name): float(value) for name, value in configured_timeout.items() if name != "default"
            }
        else:
            self.timeout_seconds = float(configured_timeout)
        configured_thinking = config.get("thinking_budget")
        self.thinking_budget: int | None = None
        self.thinking_by_schema: dict[str, int] = {}
        if isinstance(configured_thinking, dict):
            if configured_thinking.get("default") is not None:
                self.thinking_budget = int(configured_thinking["default"])
            self.thinking_by_schema = {
                str(name): int(value)
                for name, value in configured_thinking.items()
                if name != "default" and value is not None
            }
        elif configured_thinking is not None:
            self.thinking_budget = int(configured_thinking)
        self.fallback_provider = (
            fallback_provider or self._settings_fallback(settings, config) if allow_fallback_provider else None
        )
        self.usage_logger = usage_logger or DailyUsageLogger(config.get("usage_log_dir", settings.llm_usage_log_dir))
        self.input_cost_per_1k = float(config.get("input_cost_per_1k", settings.llm_input_cost_per_1k))
        self.output_cost_per_1k = float(config.get("output_cost_per_1k", settings.llm_output_cost_per_1k))
        self.backoff_seconds = backoff_seconds

    async def structured(
        self,
        prompt: str | LLMRequest,
        output_schema: type[T],
        *,
        deadline_monotonic: float | None = None,
        remaining_seconds: float | None = None,
    ) -> T:
        """Generate a structured response within one optional end-to-end budget.

        ``deadline_monotonic`` must use the same monotonic clock as
        :func:`time.perf_counter`. ``remaining_seconds`` is a convenience for
        callers that only have a remaining budget. The budget covers gateway
        retries, backoff, and fallback-provider attempts, rather than resetting
        for every provider call.
        """

        if deadline_monotonic is not None and remaining_seconds is not None:
            raise ValueError("Pass either deadline_monotonic or remaining_seconds, not both")
        if remaining_seconds is not None:
            deadline_monotonic = perf_counter() + max(0.0, float(remaining_seconds))
        if _deadline_expired(deadline_monotonic):
            raise LLMProviderError("LLM request deadline exceeded before provider attempt")

        logical_request_id = str(uuid4())
        try:
            return await self._structured_with_provider(
                self.provider,
                prompt,
                output_schema,
                logical_request_id=logical_request_id,
                provider_sequence=1,
                deadline_monotonic=deadline_monotonic,
            )
        except LLMProviderError as e:
            last_error: Exception = e

        if _deadline_expired(deadline_monotonic):
            raise LLMProviderError(f"LLM request failed: {last_error}") from last_error

        if self.fallback_provider is not None:
            try:
                return await self._structured_with_provider(
                    self.fallback_provider,
                    prompt,
                    output_schema,
                    logical_request_id=logical_request_id,
                    provider_sequence=2,
                    deadline_monotonic=deadline_monotonic,
                )
            except LLMProviderError as e:
                last_error = e

        raise LLMProviderError(f"LLM request failed: {last_error}") from last_error

    async def _structured_with_provider(
        self,
        provider: LLMProvider,
        prompt: str | LLMRequest,
        output_schema: type[T],
        *,
        logical_request_id: str,
        provider_sequence: int,
        deadline_monotonic: float | None,
    ) -> T:
        last_error: Exception | None = None
        timeout_seconds = self.timeout_by_schema.get(
            output_schema.__name__,
            self.timeout_seconds,
        )
        thinking_budget = self.thinking_by_schema.get(output_schema.__name__, self.thinking_budget)
        for attempt in range(self.retries + 1):
            attempt_timeout = _bounded_timeout(timeout_seconds, deadline_monotonic)
            if attempt_timeout <= 0:
                last_error = TimeoutError("LLM request deadline exceeded")
                break
            started_at = perf_counter()
            raw: str | None = None
            provider_result: LLMProviderResult | None = None
            clear_usage = getattr(provider, "clear_usage", None)
            if callable(clear_usage):
                clear_usage()
            try:
                structured_request = getattr(provider, "generate_structured_request_response", None) or getattr(
                    provider, "generate_structured_request", None
                )
                structured_generate = getattr(provider, "generate_structured_response", None) or getattr(
                    provider, "generate_structured", None
                )
                plain_request = getattr(provider, "generate_request_response", None) or getattr(
                    provider, "generate_request", None
                )
                plain_generate = (
                    getattr(provider, "generate_with_metadata", None)
                    or getattr(provider, "generate_response", None)
                    or getattr(provider, "generate", None)
                )
                if isinstance(prompt, LLMRequest) and structured_request is not None:
                    request = structured_request(
                        prompt,
                        output_schema,
                        attempt_timeout,
                        **_thinking_kwargs(structured_request, thinking_budget),
                    )
                elif isinstance(prompt, LLMRequest) and structured_generate is None and plain_request is not None:
                    request = plain_request(
                        prompt,
                        attempt_timeout,
                        **_thinking_kwargs(plain_request, thinking_budget),
                    )
                elif structured_generate is None:
                    legacy_prompt = prompt.legacy_prompt() if isinstance(prompt, LLMRequest) else prompt
                    if plain_generate is None:
                        raise LLMProviderError("Provider does not implement a supported generation method")
                    request = plain_generate(
                        legacy_prompt,
                        attempt_timeout,
                        **_thinking_kwargs(plain_generate, thinking_budget),
                    )
                else:
                    legacy_prompt = prompt.legacy_prompt() if isinstance(prompt, LLMRequest) else prompt
                    request = structured_generate(
                        legacy_prompt,
                        output_schema,
                        attempt_timeout,
                        **_thinking_kwargs(structured_generate, thinking_budget),
                    )
                response = await asyncio.wait_for(
                    request,
                    timeout=attempt_timeout,
                )
                if isinstance(response, LLMProviderResult):
                    provider_result = response
                    raw = response.text
                else:
                    raw = response
                parsed = self._parse(raw, output_schema)
                self._log_attempt(
                    provider,
                    prompt.legacy_prompt() if isinstance(prompt, LLMRequest) else prompt,
                    raw,
                    latency_ms=(perf_counter() - started_at) * 1000,
                    logical_request_id=logical_request_id,
                    provider_sequence=provider_sequence,
                    attempt_index=attempt + 1,
                    status="success",
                    purpose=prompt.purpose if isinstance(prompt, LLMRequest) else None,
                    stage=prompt.stage if isinstance(prompt, LLMRequest) else None,
                    decision=getattr(parsed, "decision", "completed"),
                    provider_result=provider_result,
                )
                return parsed
            except (LLMProviderError, TimeoutError, ValidationError, json.JSONDecodeError) as e:
                last_error = e
                status = (
                    "invalid_response"
                    if isinstance(e, (ValidationError, json.JSONDecodeError))
                    else "timeout"
                    if isinstance(e, TimeoutError)
                    else "provider_error"
                )
                self._log_attempt(
                    provider,
                    prompt.legacy_prompt() if isinstance(prompt, LLMRequest) else prompt,
                    raw,
                    latency_ms=(perf_counter() - started_at) * 1000,
                    logical_request_id=logical_request_id,
                    provider_sequence=provider_sequence,
                    attempt_index=attempt + 1,
                    status=status,
                    purpose=prompt.purpose if isinstance(prompt, LLMRequest) else None,
                    stage=prompt.stage if isinstance(prompt, LLMRequest) else None,
                    error_type=type(e).__name__,
                    provider_result=provider_result,
                )
                if attempt < self.retries:
                    backoff_seconds = min(self.backoff_seconds * 2**attempt, 4)
                    if deadline_monotonic is not None:
                        remaining = deadline_monotonic - perf_counter()
                        if remaining <= 0:
                            last_error = TimeoutError("LLM request deadline exceeded")
                            break
                        backoff_seconds = min(backoff_seconds, remaining)
                    if backoff_seconds > 0:
                        await asyncio.sleep(backoff_seconds)

        raise LLMProviderError(f"LLM request failed: {last_error}") from last_error

    @staticmethod
    def _parse(raw: str, output_schema: type[T]) -> T:
        return output_schema.model_validate_json(LLMGateway._strip_code_fence(raw))

    @staticmethod
    def _strip_code_fence(raw: str) -> str:
        text = (raw or "").strip()
        if not text.startswith("```"):
            return raw
        without_open = text.split("\n", 1)[1] if "\n" in text else ""
        closing = without_open.rfind("```")
        return (without_open[:closing] if closing != -1 else without_open).strip()

    @staticmethod
    def _settings_fallback(settings, config: dict[str, Any]) -> LLMProvider | None:
        fallback_provider = config.get("fallback_provider") or settings.llm_fallback_provider
        if not fallback_provider:
            return None
        return get_llm_provider(
            provider=fallback_provider,
            model=config.get("fallback_model") or settings.llm_fallback_model or None,
        )

    def _log_attempt(
        self,
        provider: LLMProvider,
        prompt: str,
        raw: str | None,
        *,
        latency_ms: float,
        logical_request_id: str,
        provider_sequence: int,
        attempt_index: int,
        status: str,
        purpose: str | None = None,
        stage: str | None = None,
        decision: str | None = None,
        error_type: str | None = None,
        provider_result: LLMProviderResult | None = None,
    ) -> None:
        provider_prompt_tokens = (
            provider_result.input_tokens
            if provider_result is not None
            else getattr(provider, "last_prompt_tokens", None)
        )
        provider_completion_tokens = (
            provider_result.output_tokens
            if provider_result is not None
            else getattr(provider, "last_completion_tokens", None)
        )
        has_provider_usage = provider_prompt_tokens is not None and provider_completion_tokens is not None
        has_response = raw is not None
        prompt_tokens = (
            int(provider_prompt_tokens) if has_provider_usage else len(prompt.split()) if has_response else None
        )
        completion_tokens = (
            int(provider_completion_tokens)
            if has_provider_usage
            else len(raw.split())
            if has_response and raw
            else 0
            if has_response
            else None
        )
        cached_input_tokens = (
            int(
                (
                    provider_result.cached_input_tokens
                    if provider_result is not None
                    else getattr(provider, "last_cached_input_tokens", 0)
                )
                or 0
            )
            if has_provider_usage
            else 0
            if has_response
            else None
        )
        cost_usd = (
            (prompt_tokens * self.input_cost_per_1k + completion_tokens * self.output_cost_per_1k) / 1000
            if prompt_tokens is not None and completion_tokens is not None
            else None
        )
        self.usage_logger.log(
            provider=str(getattr(provider, "provider_name", provider.__class__.__name__)),
            model=provider.model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            attempts=attempt_index,
            purpose=purpose,
            stage=stage,
            decision=decision,
            logical_request_id=logical_request_id,
            response_model=(
                provider_result.response_model
                if provider_result is not None
                else getattr(provider, "last_response_model", None)
            ),
            provider_sequence=provider_sequence,
            attempt_index=attempt_index,
            status=status,
            cached_input_tokens=cached_input_tokens,
            token_source="provider" if has_provider_usage else "estimated" if has_response else "unavailable",
            error_type=error_type,
            finish_reason=(
                provider_result.finish_reason
                if provider_result is not None
                else getattr(provider, "last_finish_reason", None)
            ),
            response_id=(
                provider_result.response_id
                if provider_result is not None
                else getattr(provider, "last_response_id", None)
            ),
            refusal_detected=(
                provider_result.refusal_detected
                if provider_result is not None
                else getattr(provider, "last_refusal_detected", None)
            ),
        )
