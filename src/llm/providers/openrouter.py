from src.config import get_settings
from src.llm.base import LLMProviderError, LLMProviderResult
from src.llm.config_file import load_llm_config, resolve_temperature
from src.llm.request import LLMRequest


class OpenRouterProvider:
    provider_name = "openrouter"

    def __init__(self, model: str):
        self.model = model
        self.clear_usage()

    def clear_usage(self) -> None:
        self.last_prompt_tokens: int | None = None
        self.last_cached_input_tokens: int | None = None
        self.last_completion_tokens: int | None = None
        self.last_response_model: str | None = None

    async def generate(self, prompt: str, timeout_seconds: float) -> str:
        result = await self.generate_with_metadata(prompt, timeout_seconds)
        self._remember(result)
        return result.text

    async def generate_response(self, prompt: str, timeout_seconds: float) -> LLMProviderResult:
        return await self.generate_with_metadata(prompt, timeout_seconds)

    async def generate_with_metadata(self, prompt: str, timeout_seconds: float) -> LLMProviderResult:
        return await self.generate_request_response(
            LLMRequest(instructions="", user_content=prompt, purpose="legacy", stage="legacy"),
            timeout_seconds,
        )

    async def generate_request(self, request: LLMRequest, timeout_seconds: float) -> str:
        result = await self.generate_request_response(request, timeout_seconds)
        self._remember(result)
        return result.text

    async def generate_request_response(self, request: LLMRequest, timeout_seconds: float) -> LLMProviderResult:
        settings = get_settings()
        config = load_llm_config(settings.llm_config_path)
        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                api_key=settings.openrouter_api_key,
                base_url="https://openrouter.ai/api/v1",
                timeout=timeout_seconds,
            )
            request_options = {
                "model": self.model,
                "messages": (
                    ([{"role": "system", "content": request.instructions}] if request.instructions else [])
                    + [{"role": "user", "content": request.user_content}]
                ),
                "response_format": {"type": "json_object"},
            }
            temperature = resolve_temperature(config, self.model, settings.llm_temperature)
            if temperature is not None:
                request_options["temperature"] = temperature
            if request.max_completion_tokens is not None:
                request_options["max_tokens"] = request.max_completion_tokens
            response = await client.chat.completions.create(
                **request_options,
            )
            usage = getattr(response, "usage", None)
            prompt_details = getattr(usage, "prompt_tokens_details", None) if usage else None
            return LLMProviderResult(
                text=response.choices[0].message.content or "",
                input_tokens=int(usage.prompt_tokens) if usage else None,
                cached_input_tokens=int(getattr(prompt_details, "cached_tokens", 0) or 0) if usage else None,
                output_tokens=int(usage.completion_tokens) if usage else None,
                response_model=getattr(response, "model", None),
            )
        except Exception as e:
            raise LLMProviderError(str(e)) from e

    def _remember(self, result: LLMProviderResult) -> None:
        self.last_prompt_tokens = result.input_tokens
        self.last_cached_input_tokens = result.cached_input_tokens
        self.last_completion_tokens = result.output_tokens
        self.last_response_model = result.response_model
