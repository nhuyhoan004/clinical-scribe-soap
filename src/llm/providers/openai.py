from typing import Any

from pydantic import BaseModel

from src.config import get_settings
from src.llm.base import LLMProviderError, LLMProviderResult
from src.llm.config_file import load_llm_config, resolve_temperature
from src.llm.request import LLMRequest


def _strict_json_schema(output_schema: type[BaseModel]) -> dict[str, Any]:
    """Adapt a Pydantic schema to the strict subset required by OpenAI."""

    schema = output_schema.model_json_schema()
    _ensure_strict_schema(schema)
    return schema


def _ensure_strict_schema(value: object) -> None:
    if isinstance(value, list):
        for item in value:
            _ensure_strict_schema(item)
        return
    if not isinstance(value, dict):
        return

    definitions = value.get("$defs")
    if isinstance(definitions, dict):
        for definition in definitions.values():
            _ensure_strict_schema(definition)

    properties = value.get("properties")
    if isinstance(properties, dict):
        value["additionalProperties"] = False
        value["required"] = list(properties)
        for property_schema in properties.values():
            _ensure_strict_schema(property_schema)

    for key in ("items", "anyOf", "oneOf", "allOf"):
        _ensure_strict_schema(value.get(key))

    if value.get("default") is None:
        value.pop("default", None)


class OpenAIProvider:
    provider_name = "openai"

    def __init__(self, model: str, *, base_url: str | None = None):
        self.model = model
        self.base_url = base_url.rstrip("/") if base_url else None
        self._client = None
        self.clear_usage()

    def clear_usage(self) -> None:
        self.last_prompt_tokens: int | None = None
        self.last_cached_input_tokens: int | None = None
        self.last_completion_tokens: int | None = None
        self.last_response_model: str | None = None
        self.last_finish_reason: str | None = None
        self.last_response_id: str | None = None
        self.last_refusal_detected: bool | None = None

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        """Văn bản TRẦN — không ràng buộc định dạng JSON.

        Trước đây hàm này gửi `response_format={"type": "json_object"}`, và OpenAI
        từ chối với 400: *"'messages' must contain the word 'json' in some form, to
        use 'response_format' of type 'json_object'"*. Prompt của trợ lý ghi chú là
        câu hỏi lâm sàng tiếng Việt, không có chữ "json" — nên `POST /chat` LUÔN
        thất bại với provider OpenAI, bất kể khoá nào. Trên giao diện nó hiện thành
        "Trợ lý không trả lời được lúc này", và log chỉ ghi tên loại lỗi nên không
        lần ra được nguyên nhân.

        Đường JSON có cơ chế riêng là `generate_structured`; chỗ này không cần.
        """
        result = await self.generate_with_metadata(
            prompt,
            timeout_seconds,
        )
        self._remember(result)
        return result.text

    async def generate_response(self, prompt: str, timeout_seconds: float) -> LLMProviderResult:
        return await self.generate_with_metadata(prompt, timeout_seconds)

    async def generate_with_metadata(self, prompt: str, timeout_seconds: float) -> LLMProviderResult:
        return await self._generate_response(prompt, timeout_seconds, response_format=None, schema_name=None)

    async def generate_structured(
        self,
        prompt: str,
        output_schema: type[BaseModel],
        timeout_seconds: float,
    ) -> str:
        result = await self.generate_structured_response(prompt, output_schema, timeout_seconds)
        self._remember(result)
        return result.text

    async def generate_structured_response(
        self,
        prompt: str,
        output_schema: type[BaseModel],
        timeout_seconds: float,
    ) -> LLMProviderResult:
        return await self._generate_response(
            prompt,
            timeout_seconds,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": output_schema.__name__,
                    "strict": True,
                    "schema": _strict_json_schema(output_schema),
                },
            },
            schema_name=output_schema.__name__,
        )

    async def generate_request(self, request: LLMRequest, timeout_seconds: float) -> str:
        result = await self.generate_request_response(request, timeout_seconds)
        self._remember(result)
        return result.text

    async def generate_request_response(self, request: LLMRequest, timeout_seconds: float) -> LLMProviderResult:
        return await self._generate_request_response(request, timeout_seconds, response_format=None, schema_name=None)

    async def generate_structured_request(
        self,
        request: LLMRequest,
        output_schema: type[BaseModel],
        timeout_seconds: float,
    ) -> str:
        result = await self.generate_structured_request_response(request, output_schema, timeout_seconds)
        self._remember(result)
        return result.text

    async def generate_structured_request_response(
        self,
        request: LLMRequest,
        output_schema: type[BaseModel],
        timeout_seconds: float,
    ) -> LLMProviderResult:
        return await self._generate_request_response(
            request,
            timeout_seconds,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": output_schema.__name__,
                    "strict": True,
                    "schema": _strict_json_schema(output_schema),
                },
            },
            schema_name=output_schema.__name__,
        )

    async def _generate_response(
        self,
        prompt: str,
        timeout_seconds: float,
        response_format: dict[str, object] | None,
        schema_name: str | None,
    ) -> LLMProviderResult:
        return await self._generate_request_response(
            LLMRequest(
                instructions="",
                user_content=prompt,
                purpose="legacy",
                stage="legacy",
            ),
            timeout_seconds,
            response_format=response_format,
            schema_name=schema_name,
        )

    async def _generate_request_response(
        self,
        request: LLMRequest,
        timeout_seconds: float,
        response_format: dict[str, object] | None,
        schema_name: str | None,
    ) -> LLMProviderResult:
        settings = get_settings()
        config = load_llm_config(settings.llm_config_path)
        try:
            if self._client is None:
                from openai import AsyncOpenAI

                # LUÔN truyền base_url, kể cả khi dùng endpoint chính thức.
                #
                # Không truyền thì SDK tự đọc biến môi trường `OPENAI_BASE_URL` —
                # và `docker-compose.yml` luôn đặt biến đó (`${OPENAI_BASE_URL:-}`),
                # nên khi không cấu hình proxy thì nó là CHUỖI RỖNG. SDK nhận chuỗi
                # rỗng làm base_url thật, mọi request chết với "Connection error" —
                # thông điệp không hề gợi ra nguyên nhân. Biến rỗng còn tệ hơn biến
                # không tồn tại, và ta không kiểm soát được compose có đặt nó hay không.
                #
                # Truyền tường minh thì cấu hình của app là nguồn quyết định duy nhất.
                self._client = AsyncOpenAI(
                    api_key=settings.openai_api_key,
                    base_url=(self.base_url or settings.openai_base_url.strip() or "https://api.openai.com/v1"),
                    # Retry ownership lives in LLMGateway so the total number of
                    # attempts and its latency budget stay observable/predictable.
                    max_retries=0,
                )
            messages: list[dict[str, str]] = []
            if request.instructions:
                messages.append({"role": "system", "content": request.instructions})
            messages.append({"role": "user", "content": request.user_content})
            request_options: dict[str, object] = {
                "model": self.model,
                "messages": messages,
                "timeout": timeout_seconds,
            }
            # Omitted entirely for models that only accept their default; see
            # resolve_temperature for why sending it looks like an auth failure.
            temperature = resolve_temperature(config, self.model, settings.llm_temperature)
            if temperature is not None:
                request_options["temperature"] = temperature
            # Chỉ gửi `response_format` khi thật sự cần ràng buộc định dạng. Gửi
            # `None` cho OpenAI cũng là một giá trị hợp lệ nhưng vô nghĩa, còn gửi
            # `json_object` cho một lời gọi văn bản trần thì bị từ chối thẳng.
            if response_format is not None:
                request_options["response_format"] = response_format
            configured_base_url = self.base_url or settings.openai_base_url.strip() or "https://api.openai.com/v1"
            if request.safety_identifier and _is_official_openai_url(configured_base_url):
                request_options["safety_identifier"] = request.safety_identifier
            reasoning_config = config.get("reasoning_effort")
            reasoning_effort = (
                reasoning_config.get(self.model, reasoning_config.get("default"))
                if isinstance(reasoning_config, dict)
                else reasoning_config
            )
            if reasoning_effort:
                request_options["reasoning_effort"] = reasoning_effort
            token_limits = config.get("max_completion_tokens", {})
            if request.max_completion_tokens is not None:
                request_options["max_completion_tokens"] = request.max_completion_tokens
            elif isinstance(token_limits, dict):
                max_completion_tokens = token_limits.get(
                    schema_name,
                    token_limits.get("default"),
                )
                if max_completion_tokens is not None:
                    request_options["max_completion_tokens"] = int(max_completion_tokens)
            response = await self._client.chat.completions.create(**request_options)
            usage = getattr(response, "usage", None)
            prompt_details = getattr(usage, "prompt_tokens_details", None) if usage else None
            choice = response.choices[0]
            message = choice.message
            finish_reason = getattr(choice, "finish_reason", None)
            response_id = getattr(response, "id", None)
            return LLMProviderResult(
                text=message.content or "",
                input_tokens=int(usage.prompt_tokens) if usage else None,
                cached_input_tokens=int(getattr(prompt_details, "cached_tokens", 0) or 0) if usage else None,
                output_tokens=int(usage.completion_tokens) if usage else None,
                response_model=getattr(response, "model", None),
                finish_reason=str(finish_reason) if finish_reason is not None else None,
                response_id=str(response_id) if response_id is not None else None,
                refusal_detected=bool(getattr(message, "refusal", None)),
            )
        except Exception as e:
            raise LLMProviderError(str(e)) from e

    def _remember(self, result: LLMProviderResult) -> None:
        self.last_prompt_tokens = result.input_tokens
        self.last_cached_input_tokens = result.cached_input_tokens
        self.last_completion_tokens = result.output_tokens
        self.last_response_model = result.response_model
        self.last_finish_reason = result.finish_reason
        self.last_response_id = result.response_id
        self.last_refusal_detected = result.refusal_detected


def _is_official_openai_url(base_url: str) -> bool:
    from urllib.parse import urlparse

    return (urlparse(base_url).hostname or "").casefold() == "api.openai.com"
