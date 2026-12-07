import sys
from types import SimpleNamespace

import pytest

from src.extraction.event_models import CandidateEventsLLMOutput
from src.llm.providers.groq import GroqProvider
from src.llm.providers.openai import OpenAIProvider, _strict_json_schema
from src.llm.providers.openrouter import OpenRouterProvider
from src.llm.request import LLMRequest
from src.soap.models import SOAPOutput, SOAPRenderOutput


class FakeCompletions:
    kwargs = {}

    async def create(self, **kwargs):
        FakeCompletions.kwargs = kwargs
        message = SimpleNamespace(content='{"text": "ok"}', refusal=None)
        usage = SimpleNamespace(
            prompt_tokens=7,
            completion_tokens=3,
            prompt_tokens_details=SimpleNamespace(cached_tokens=2),
        )
        return SimpleNamespace(
            id="chatcmpl-test",
            model="gpt-test-response",
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=usage,
        )


class FakeAsyncOpenAI:
    kwargs = {}
    instances = 0

    def __init__(self, **kwargs):
        FakeAsyncOpenAI.instances += 1
        FakeAsyncOpenAI.kwargs = kwargs
        self.chat = SimpleNamespace(completions=FakeCompletions())


@pytest.mark.asyncio
async def test_groq_provider_requests_json_object(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await GroqProvider(model="test-model").generate("return json", timeout_seconds=1)

    assert FakeCompletions.kwargs["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_openai_provider_requests_pydantic_json_schema(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await OpenAIProvider(model="gpt-5-nano").generate_structured("return SOAP", SOAPRenderOutput, timeout_seconds=1)

    response_format = FakeCompletions.kwargs["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["name"] == "SOAPRenderOutput"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["schema"] == _strict_json_schema(SOAPRenderOutput)
    assert FakeCompletions.kwargs["reasoning_effort"] == "minimal"
    assert FakeCompletions.kwargs["max_completion_tokens"] == 2048
    assert FakeCompletions.kwargs["timeout"] == 1
    assert FakeAsyncOpenAI.kwargs["max_retries"] == 0


@pytest.mark.asyncio
async def test_openai_provider_returns_phi_free_response_metadata(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    result = await OpenAIProvider(model="gpt-5-nano").generate_response("prompt", timeout_seconds=1)

    assert result.finish_reason == "stop"
    assert result.response_id == "chatcmpl-test"
    assert result.refusal_detected is False


@pytest.mark.asyncio
async def test_openai_provider_records_only_boolean_refusal_indicator(monkeypatch):
    class RefusalCompletions:
        async def create(self, **kwargs):
            del kwargs
            message = SimpleNamespace(content=None, refusal="sensitive provider refusal detail")
            return SimpleNamespace(
                id="chatcmpl-refusal",
                model="gpt-test-response",
                choices=[SimpleNamespace(message=message, finish_reason="stop")],
                usage=None,
            )

    class RefusalAsyncOpenAI:
        def __init__(self, **kwargs):
            del kwargs
            self.chat = SimpleNamespace(completions=RefusalCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=RefusalAsyncOpenAI))

    result = await OpenAIProvider(model="gpt-5-nano").generate_response("prompt", timeout_seconds=1)

    assert result.refusal_detected is True
    assert "sensitive" not in repr(result)


@pytest.mark.asyncio
async def test_openai_provider_reuses_one_async_client(monkeypatch):
    FakeAsyncOpenAI.instances = 0
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    provider = OpenAIProvider(model="gpt-5-nano")

    await provider.generate_structured("first", SOAPOutput, timeout_seconds=1)
    await provider.generate_structured("second", SOAPOutput, timeout_seconds=1)

    assert FakeAsyncOpenAI.instances == 1


@pytest.mark.asyncio
async def test_openai_provider_passes_compatible_base_url(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await OpenAIProvider(
        model="gpt-4o-mini",
        base_url="https://api.shopaikey.com/v1/",
    ).generate_structured("return SOAP", SOAPOutput, timeout_seconds=1)

    assert str(FakeAsyncOpenAI.kwargs["base_url"]) == "https://api.shopaikey.com/v1"


@pytest.mark.asyncio
async def test_openai_provider_strictifies_tolerant_pydantic_schema(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await OpenAIProvider(model="gpt-5-nano").generate_structured(
        "return events", CandidateEventsLLMOutput, timeout_seconds=1
    )

    schema = FakeCompletions.kwargs["response_format"]["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["turns"]
    for definition in schema["$defs"].values():
        if definition.get("type") == "object":
            assert definition["additionalProperties"] is False
            assert definition["required"] == list(definition["properties"])


@pytest.mark.asyncio
async def test_openai_provider_does_not_force_json_on_plain_generate(monkeypatch):
    """`generate()` là văn bản trần — KHÔNG được ép `response_format` JSON.

    Test này thay cho `test_openai_provider_keeps_unstructured_generate_json_mode`,
    vốn khoá đúng hành vi gây lỗi: OpenAI trả 400 *"'messages' must contain the word
    'json' ... to use 'response_format' of type 'json_object'"* khi prompt không có
    chữ "json". Prompt của trợ lý ghi chú là câu hỏi lâm sàng tiếng Việt, nên
    `POST /chat` luôn thất bại — giao diện chỉ hiện "Trợ lý không trả lời được".

    Prompt trong test cố ý KHÔNG chứa chữ "json", đúng như prompt thật.
    """
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await OpenAIProvider(model="gpt-4o-mini").generate("Tóm tắt ca khám trong 3 câu", timeout_seconds=1)

    assert "response_format" not in FakeCompletions.kwargs


@pytest.mark.asyncio
async def test_openai_provider_still_constrains_structured_output(monkeypatch):
    """Đường có cấu trúc thì VẪN phải ràng buộc schema — không nới cả hai đường."""
    from pydantic import BaseModel

    class Tiny(BaseModel):
        text: str

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await OpenAIProvider(model="gpt-4o-mini").generate_structured("trả JSON", Tiny, timeout_seconds=1)

    assert FakeCompletions.kwargs["response_format"]["type"] == "json_schema"


@pytest.mark.asyncio
async def test_openai_request_separates_trusted_and_untrusted_messages(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    request = LLMRequest(
        instructions="trusted policy",
        user_content="untrusted transcript",
        purpose="test",
        stage="test",
        safety_identifier="usr_hmac",
        max_completion_tokens=256,
    )

    # Ghim endpoint chính thức: máy dev có thể cấu hình proxy trong `.env`, và
    # proxy cố ý không nhận tham số OpenAI-only `safety_identifier`.
    await OpenAIProvider(model="gpt-4o-mini", base_url="https://api.openai.com/v1").generate_structured_request(
        request, SOAPOutput, timeout_seconds=1
    )

    assert FakeCompletions.kwargs["messages"] == [
        {"role": "system", "content": "trusted policy"},
        {"role": "user", "content": "untrusted transcript"},
    ]
    assert FakeCompletions.kwargs["safety_identifier"] == "usr_hmac"
    assert FakeCompletions.kwargs["max_completion_tokens"] == 256


@pytest.mark.asyncio
async def test_custom_openai_base_url_does_not_receive_safety_identifier(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    request = LLMRequest(
        instructions="trusted",
        user_content="untrusted",
        purpose="test",
        stage="test",
        safety_identifier="usr_hmac",
    )

    await OpenAIProvider(model="gpt-4o-mini", base_url="https://proxy.example/v1").generate_request(
        request, timeout_seconds=1
    )

    assert "safety_identifier" not in FakeCompletions.kwargs


@pytest.mark.asyncio
async def test_openrouter_provider_uses_openrouter_base_url(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))

    await OpenRouterProvider(model="test-model").generate("return json", timeout_seconds=1)

    assert str(FakeAsyncOpenAI.kwargs["base_url"]) == "https://openrouter.ai/api/v1"
    assert FakeCompletions.kwargs["response_format"] == {"type": "json_object"}
