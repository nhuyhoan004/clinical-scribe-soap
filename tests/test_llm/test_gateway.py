import asyncio
import json

import pytest
from pydantic import BaseModel

from src.config import get_settings
from src.extraction.event_models import CandidateEventsLLMOutput
from src.llm.base import LLMProviderError, LLMProviderResult
from src.llm.gateway import LLMGateway
from src.llm.request import LLMRequest
from src.llm.usage import DailyUsageLogger


class TinyOutput(BaseModel):
    text: str


class FlakyProvider:
    model = "fake"

    def __init__(self):
        self.calls = 0

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        self.calls += 1
        if self.calls == 1:
            raise LLMProviderError("temporary")
        return '{"text": "ok"}'


class BrokenProvider:
    model = "fake"

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        raise LLMProviderError("down")


class BackupProvider:
    model = "backup"

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        return '{"text": "backup"}'


class UsageProvider:
    model = "usage"
    last_prompt_tokens = 10
    last_completion_tokens = 5

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        return '{"text": "ok"}'


class InvalidJsonThenValidProvider:
    model = "fake"

    def __init__(self):
        self.calls = 0

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        self.calls += 1
        return "not-json" if self.calls == 1 else '{"text": "valid-after-retry"}'


class SchemaAwareProvider:
    model = "schema-aware"

    def __init__(self):
        self.calls = 0
        self.output_schema = None

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        raise AssertionError("structured gateway call must not use legacy generate")

    async def generate_structured(self, prompt: str, output_schema, timeout_seconds: float) -> str:
        self.calls += 1
        self.output_schema = output_schema
        return '{"text": "schema-aware"}'


class TimeoutRecordingProvider:
    model = "timeout-recorder"

    def __init__(self):
        self.timeouts = []

    async def generate_structured(self, prompt, output_schema, timeout_seconds):
        self.timeouts.append(timeout_seconds)
        if output_schema is CandidateEventsLLMOutput:
            return '{"turns": []}'
        return '{"text": "ok"}'


@pytest.mark.asyncio
async def test_gateway_returns_pydantic_structured_output_after_retry(tmp_path):
    provider = FlakyProvider()
    logger = DailyUsageLogger(log_dir=tmp_path)
    gateway = LLMGateway(
        provider=provider,
        retries=1,
        usage_logger=logger,
        backoff_seconds=0,
    )

    result = await gateway.structured("prompt", TinyOutput)

    assert result == TinyOutput(text="ok")
    assert provider.calls == 2
    records = [json.loads(line) for line in logger.path.read_text(encoding="utf-8").splitlines()]
    assert [record["status"] for record in records] == ["provider_error", "success"]
    assert [record["attempt_index"] for record in records] == [1, 2]
    assert all(record["logical_request_id"] == records[0]["logical_request_id"] for record in records)
    assert all(record["latency_ms"] >= 0 for record in records)


@pytest.mark.asyncio
async def test_gateway_switches_to_fallback_provider_after_primary_fails(tmp_path):
    logger = DailyUsageLogger(log_dir=tmp_path)
    gateway = LLMGateway(
        provider=BrokenProvider(),
        fallback_provider=BackupProvider(),
        retries=1,
        backoff_seconds=0,
        usage_logger=logger,
    )

    result = await gateway.structured("prompt", TinyOutput)

    assert result == TinyOutput(text="backup")
    records = [json.loads(line) for line in logger.path.read_text(encoding="utf-8").splitlines()]
    assert [record["provider_sequence"] for record in records] == [1, 1, 2]
    assert records[-1]["status"] == "success"


@pytest.mark.asyncio
async def test_gateway_logs_provider_usage_tokens(tmp_path):
    logger = DailyUsageLogger(log_dir=tmp_path)
    gateway = LLMGateway(provider=UsageProvider(), retries=0, usage_logger=logger)

    await gateway.structured("prompt", TinyOutput)

    assert logger.daily_total()["total_tokens"] == 15


@pytest.mark.asyncio
async def test_gateway_retries_invalid_structured_json(tmp_path):
    provider = InvalidJsonThenValidProvider()
    logger = DailyUsageLogger(log_dir=tmp_path)
    gateway = LLMGateway(
        provider=provider,
        retries=1,
        usage_logger=logger,
        backoff_seconds=0,
    )

    result = await gateway.structured("prompt", TinyOutput)

    assert result == TinyOutput(text="valid-after-retry")
    assert provider.calls == 2
    records = [json.loads(line) for line in logger.path.read_text(encoding="utf-8").splitlines()]
    assert [record["status"] for record in records] == ["invalid_response", "success"]
    assert all(record["token_source"] == "estimated" for record in records)


@pytest.mark.asyncio
async def test_gateway_passes_schema_to_schema_aware_provider():
    provider = SchemaAwareProvider()
    gateway = LLMGateway(provider=provider, retries=0, backoff_seconds=0)

    result = await gateway.structured("prompt", TinyOutput)

    assert result == TinyOutput(text="schema-aware")
    assert provider.calls == 1
    assert provider.output_schema is TinyOutput


@pytest.mark.asyncio
async def test_gateway_applies_schema_specific_timeouts(tmp_path):
    provider = TimeoutRecordingProvider()
    gateway = LLMGateway(
        provider=provider,
        retries=0,
        usage_logger=DailyUsageLogger(log_dir=tmp_path),
    )

    await gateway.structured("events", CandidateEventsLLMOutput)
    await gateway.structured("other", TinyOutput)

    assert provider.timeouts == [60.0, 60.0]


@pytest.mark.asyncio
async def test_gateway_bounds_provider_timeout_by_remaining_budget(tmp_path):
    provider = TimeoutRecordingProvider()
    gateway = LLMGateway(
        provider=provider,
        retries=0,
        timeout_seconds=10,
        usage_logger=DailyUsageLogger(log_dir=tmp_path),
    )

    result = await gateway.structured("prompt", TinyOutput, remaining_seconds=0.5)

    assert result == TinyOutput(text="ok")
    assert len(provider.timeouts) == 1
    assert 0 < provider.timeouts[0] <= 0.5


@pytest.mark.asyncio
async def test_gateway_expired_budget_does_not_start_provider(tmp_path):
    provider = TimeoutRecordingProvider()
    gateway = LLMGateway(
        provider=provider,
        retries=3,
        usage_logger=DailyUsageLogger(log_dir=tmp_path),
    )

    with pytest.raises(LLMProviderError, match="deadline exceeded"):
        await gateway.structured("prompt", TinyOutput, remaining_seconds=0)

    assert provider.timeouts == []


@pytest.mark.asyncio
async def test_gateway_deadline_covers_retries_and_fallback(tmp_path):
    class BlockingProvider:
        model = "blocking"

        def __init__(self):
            self.calls = 0

        async def generate(self, prompt: str, timeout_seconds: float) -> str:
            del prompt, timeout_seconds
            self.calls += 1
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    class CountingFallback:
        model = "fallback"

        def __init__(self):
            self.calls = 0

        async def generate(self, prompt: str, timeout_seconds: float) -> str:
            del prompt, timeout_seconds
            self.calls += 1
            return '{"text": "fallback"}'

    primary = BlockingProvider()
    fallback = CountingFallback()
    gateway = LLMGateway(
        provider=primary,
        fallback_provider=fallback,
        retries=2,
        timeout_seconds=10,
        backoff_seconds=1,
        usage_logger=DailyUsageLogger(log_dir=tmp_path),
    )

    with pytest.raises(LLMProviderError, match="deadline"):
        await gateway.structured("prompt", TinyOutput, remaining_seconds=0.02)

    assert primary.calls == 1
    assert fallback.calls == 0


@pytest.mark.asyncio
async def test_concurrent_gateway_calls_keep_response_metadata_request_scoped(tmp_path):
    class ConcurrentMetadataProvider:
        model = "requested-model"
        provider_name = "openai"

        async def generate_response(self, prompt: str, timeout_seconds: float) -> LLMProviderResult:
            del timeout_seconds
            if prompt == "slow":
                await asyncio.sleep(0.02)
                return LLMProviderResult(
                    text='{"text": "slow"}',
                    input_tokens=101,
                    cached_input_tokens=11,
                    output_tokens=21,
                    response_model="response-slow",
                    finish_reason="stop",
                    response_id="chatcmpl-slow",
                    refusal_detected=False,
                )
            await asyncio.sleep(0.001)
            return LLMProviderResult(
                text='{"text": "fast"}',
                input_tokens=202,
                cached_input_tokens=12,
                output_tokens=22,
                response_model="response-fast",
                finish_reason="length",
                response_id="chatcmpl-fast",
                refusal_detected=True,
            )

    logger = DailyUsageLogger(log_dir=tmp_path)
    gateway = LLMGateway(
        provider=ConcurrentMetadataProvider(),
        retries=0,
        usage_logger=logger,
    )

    slow, fast = await asyncio.gather(
        gateway.structured(
            LLMRequest(
                instructions="",
                user_content="slow",
                purpose="extraction_initial",
                stage="extraction",
            ),
            TinyOutput,
        ),
        gateway.structured(
            LLMRequest(
                instructions="",
                user_content="fast",
                purpose="extraction_recovery",
                stage="extraction",
            ),
            TinyOutput,
        ),
    )

    assert (slow.text, fast.text) == ("slow", "fast")
    records = [json.loads(line) for line in logger.path.read_text(encoding="utf-8").splitlines()]
    usage_by_model = {
        record["response_model"]: (
            record["input_tokens"],
            record["cached_input_tokens"],
            record["output_tokens"],
        )
        for record in records
    }
    assert usage_by_model == {
        "response-slow": (101, 11, 21),
        "response-fast": (202, 12, 22),
    }
    assert all(record["token_source"] == "provider" for record in records)
    assert {record["purpose"] for record in records} == {
        "extraction_initial",
        "extraction_recovery",
    }
    metadata_by_id = {
        record["response_id"]: (record["finish_reason"], record["refusal_detected"]) for record in records
    }
    assert metadata_by_id == {
        "chatcmpl-slow": ("stop", False),
        "chatcmpl-fast": ("length", True),
    }


@pytest.mark.asyncio
async def test_invalid_structured_response_logs_its_own_provider_metadata(tmp_path):
    class InvalidEnvelopeThenValidProvider:
        model = "requested-model"
        provider_name = "openai"

        def __init__(self):
            self.calls = 0

        async def generate_response(self, prompt: str, timeout_seconds: float) -> LLMProviderResult:
            del prompt, timeout_seconds
            self.calls += 1
            if self.calls == 1:
                return LLMProviderResult(
                    text="not-json",
                    input_tokens=31,
                    cached_input_tokens=3,
                    output_tokens=7,
                    response_model="invalid-response-model",
                )
            return LLMProviderResult(
                text='{"text": "ok"}',
                input_tokens=41,
                cached_input_tokens=4,
                output_tokens=8,
                response_model="valid-response-model",
            )

    logger = DailyUsageLogger(log_dir=tmp_path)
    gateway = LLMGateway(
        provider=InvalidEnvelopeThenValidProvider(),
        retries=1,
        backoff_seconds=0,
        usage_logger=logger,
    )

    await gateway.structured("prompt", TinyOutput)

    records = [json.loads(line) for line in logger.path.read_text(encoding="utf-8").splitlines()]
    assert [(record["status"], record["input_tokens"], record["output_tokens"]) for record in records] == [
        ("invalid_response", 31, 7),
        ("success", 41, 8),
    ]
    assert [record["response_model"] for record in records] == [
        "invalid-response-model",
        "valid-response-model",
    ]


# ---- thinking_budget --------------------------------------------------------


class ThinkingRecordingProvider:
    """Provider có nhận `thinking_budget` — giống GeminiProvider."""

    model = "thinky"

    def __init__(self):
        self.budgets: list[int | None] = []

    async def generate(self, prompt: str, timeout_seconds: float, thinking_budget: int | None = None) -> str:
        self.budgets.append(thinking_budget)
        return '{"text": "ok"}'


class NoThinkingProvider:
    """Provider KHÔNG nhận `thinking_budget` — giống OpenAIProvider."""

    model = "plain"

    def __init__(self):
        self.calls = 0

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        self.calls += 1
        return '{"text": "ok"}'


@pytest.mark.asyncio
async def test_thinking_budget_is_per_schema(tmp_path, monkeypatch):
    """Tắt thinking cho bước xếp lại ICD mà KHÔNG tắt cho bước trích xuất dữ kiện.

    Đó là lý do cấu hình khoá theo tên schema: bước xếp lại chỉ sắp lại một danh
    sách cho sẵn (đo được: tắt thinking nhanh hơn ~13 giây, cùng kết quả), còn
    trích xuất dữ kiện quyết định nội dung bệnh án.
    """
    config = tmp_path / "llm.yaml"
    config.write_text(
        "thinking_budget:\n  ICDRerankLLMOutput: 0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LLM_CONFIG_PATH", str(config))
    get_settings.cache_clear()

    # Tên LỚP là khoá tra cứu, nên hai schema chỉ khác nhau ở tên.
    class ICDRerankLLMOutput(BaseModel):
        text: str

    class CandidateFactsShape(BaseModel):
        text: str

    provider = ThinkingRecordingProvider()
    gateway = LLMGateway(provider=provider, retries=0, usage_logger=DailyUsageLogger(log_dir=tmp_path))

    await gateway.structured("rerank", ICDRerankLLMOutput)
    await gateway.structured("facts", CandidateFactsShape)

    # 0 cho bước xếp lại; None (giữ mặc định của model) cho bước còn lại.
    assert provider.budgets == [0, None]
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_provider_without_thinking_support_is_not_broken_by_the_setting(tmp_path, monkeypatch):
    """OpenAI không có khái niệm `thinking_budget` — cấu hình nó không được làm vỡ.

    Trước đây truyền thẳng kwargs sẽ ném `TypeError` ở đúng provider không khai
    tham số này, tức là bật cấu hình cho Gemini sẽ làm chết luồng của OpenAI.
    """
    config = tmp_path / "llm.yaml"
    config.write_text("thinking_budget: 0\n", encoding="utf-8")
    monkeypatch.setenv("LLM_CONFIG_PATH", str(config))
    get_settings.cache_clear()

    provider = NoThinkingProvider()
    gateway = LLMGateway(provider=provider, retries=0, usage_logger=DailyUsageLogger(log_dir=tmp_path))

    result = await gateway.structured("prompt", TinyOutput)

    assert result == TinyOutput(text="ok")
    assert provider.calls == 1
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_no_thinking_config_keeps_model_default(tmp_path, monkeypatch):
    """Không cấu hình gì thì KHÔNG gửi trường này — giữ hành vi mặc định của model."""
    config = tmp_path / "llm.yaml"
    config.write_text("retries: 0\n", encoding="utf-8")
    monkeypatch.setenv("LLM_CONFIG_PATH", str(config))
    get_settings.cache_clear()

    provider = ThinkingRecordingProvider()
    gateway = LLMGateway(provider=provider, retries=0, usage_logger=DailyUsageLogger(log_dir=tmp_path))

    await gateway.structured("prompt", TinyOutput)

    assert provider.budgets == [None]
    get_settings.cache_clear()
