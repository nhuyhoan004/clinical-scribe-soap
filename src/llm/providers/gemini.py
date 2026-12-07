import asyncio

from pydantic import BaseModel

from src.config import get_settings
from src.llm.base import LLMProviderError, LLMProviderResult
from src.llm.config_file import load_llm_config, resolve_temperature
from src.llm.request import LLMRequest


class GeminiProvider:
    provider_name = "gemini"

    def __init__(self, model: str):
        self.model = model
        self.clear_usage()

    def clear_usage(self) -> None:
        self.last_prompt_tokens: int | None = None
        self.last_cached_input_tokens: int | None = None
        self.last_completion_tokens: int | None = None
        self.last_response_model: str | None = None

    async def generate_structured(
        self,
        prompt: str,
        output_schema: type[BaseModel],
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> str:
        """Bắt Gemini trả JSON trần.

        Thiếu hàm này thì `LLMGateway` rơi về `generate()`, và Gemini bọc JSON
        trong khối ```json — `model_validate_json` từ chối ngay, làm cả workflow
        dừng ở bước trích xuất dữ kiện.

        Cố ý KHÔNG truyền `response_schema`: schema của các model như
        `CandidateEventsLLMOutput` lồng nhiều tầng, vượt tập con schema mà Gemini
        nhận, đưa vào là lỗi ngay từ lúc gửi request. Chỉ ràng buộc kiểu đầu ra
        là JSON; phần đúng cấu trúc do prompt và `_parse` phía gateway lo.
        """
        result = await self.generate_structured_response(
            prompt,
            output_schema,
            timeout_seconds,
            thinking_budget=thinking_budget,
        )
        self._remember(result)
        return result.text

    async def generate_structured_response(
        self,
        prompt: str,
        output_schema: type[BaseModel],
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        del output_schema
        return await self._call_response(prompt, timeout_seconds, as_json=True, thinking_budget=thinking_budget)

    async def generate(self, prompt: str, timeout_seconds: float, thinking_budget: int | None = None) -> str:
        result = await self.generate_with_metadata(prompt, timeout_seconds, thinking_budget=thinking_budget)
        self._remember(result)
        return result.text

    async def generate_response(
        self,
        prompt: str,
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        return await self.generate_with_metadata(prompt, timeout_seconds, thinking_budget=thinking_budget)

    async def generate_with_metadata(
        self,
        prompt: str,
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        return await self._call_response(prompt, timeout_seconds, as_json=False, thinking_budget=thinking_budget)

    async def generate_request(
        self, request: LLMRequest, timeout_seconds: float, thinking_budget: int | None = None
    ) -> str:
        result = await self.generate_request_response(
            request,
            timeout_seconds,
            thinking_budget=thinking_budget,
        )
        self._remember(result)
        return result.text

    async def generate_request_response(
        self,
        request: LLMRequest,
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        return await self._call_request_response(
            request,
            timeout_seconds,
            as_json=False,
            thinking_budget=thinking_budget,
        )

    async def generate_structured_request(
        self,
        request: LLMRequest,
        output_schema: type[BaseModel],
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> str:
        result = await self.generate_structured_request_response(
            request,
            output_schema,
            timeout_seconds,
            thinking_budget=thinking_budget,
        )
        self._remember(result)
        return result.text

    async def generate_structured_request_response(
        self,
        request: LLMRequest,
        output_schema: type[BaseModel],
        timeout_seconds: float,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        del output_schema
        return await self._call_request_response(
            request,
            timeout_seconds,
            as_json=True,
            thinking_budget=thinking_budget,
        )

    async def _call_response(
        self,
        prompt: str,
        timeout_seconds: float,
        *,
        as_json: bool,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        return await self._call_request_response(
            LLMRequest(instructions="", user_content=prompt, purpose="legacy", stage="legacy"),
            timeout_seconds,
            as_json=as_json,
            thinking_budget=thinking_budget,
        )

    async def _call_request_response(
        self,
        request: LLMRequest,
        timeout_seconds: float,
        *,
        as_json: bool,
        thinking_budget: int | None = None,
    ) -> LLMProviderResult:
        settings = get_settings()
        config = load_llm_config(settings.llm_config_path)

        def call_gemini() -> LLMProviderResult:
            try:
                from google import genai

                # Chỉ truyền http_options khi có cấu hình base URL riêng. Không
                # đặt thì SDK tự dùng endpoint chính thức của Google, giữ đúng
                # hành vi trước đây.
                client_options: dict[str, object] = {"api_key": settings.gemini_api_key}
                if settings.gemini_base_url.strip():
                    client_options["http_options"] = {"base_url": settings.gemini_base_url.strip()}

                client = genai.Client(**client_options)
                temperature = resolve_temperature(config, self.model, settings.llm_temperature)
                request_config: dict[str, object] = {} if temperature is None else {"temperature": temperature}
                if request.instructions:
                    request_config["system_instruction"] = request.instructions
                if request.max_completion_tokens is not None:
                    request_config["max_output_tokens"] = request.max_completion_tokens
                if as_json:
                    request_config["response_mime_type"] = "application/json"
                # Gemini 2.5 Flash bật "thinking" theo mặc định. Đo trên prompt xếp
                # lại ICD thật: 2475-3135 token suy nghĩ và +12..16 GIÂY mỗi lượt,
                # trong khi mã trả về không đổi. `thinking_budget: 0` tắt nó.
                #
                # Chỉ truyền khi được cấu hình: không đặt thì giữ đúng hành vi mặc
                # định của model, và model nào không có thinking cũng không bị gửi
                # kèm một trường nó không hiểu.
                if thinking_budget is not None:
                    request_config["thinking_config"] = {"thinking_budget": int(thinking_budget)}

                response = client.models.generate_content(
                    model=self.model,
                    contents=request.user_content,
                    config=request_config,
                )
                usage = getattr(response, "usage_metadata", None)
                return LLMProviderResult(
                    text=response.text or "",
                    input_tokens=int(getattr(usage, "prompt_token_count", 0)) if usage else None,
                    cached_input_tokens=(int(getattr(usage, "cached_content_token_count", 0) or 0) if usage else None),
                    output_tokens=int(getattr(usage, "candidates_token_count", 0)) if usage else None,
                    response_model=getattr(response, "model_version", None),
                )
            except Exception as e:
                raise LLMProviderError(str(e)) from e

        return await asyncio.wait_for(asyncio.to_thread(call_gemini), timeout=timeout_seconds)

    def _remember(self, result: LLMProviderResult) -> None:
        self.last_prompt_tokens = result.input_tokens
        self.last_cached_input_tokens = result.cached_input_tokens
        self.last_completion_tokens = result.output_tokens
        self.last_response_model = result.response_model
