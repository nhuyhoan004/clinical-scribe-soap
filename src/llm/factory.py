from src.config import get_settings
from src.llm.base import LLMProvider
from src.llm.config_file import load_llm_config
from src.llm.providers.gemini import GeminiProvider
from src.llm.providers.groq import GroqProvider
from src.llm.providers.openai import OpenAIProvider
from src.llm.providers.openrouter import OpenRouterProvider


def get_llm_provider(
    provider: str | None = None,
    model: str | None = None,
    config_path: str | None = None,
) -> LLMProvider:
    settings = get_settings()
    config = load_llm_config(config_path or settings.llm_config_path)
    provider_name = (provider or config.get("provider") or settings.llm_provider).lower()
    model_name = model or config.get("model") or settings.llm_model or settings.model_name

    providers = {
        "groq": GroqProvider,
        "gemini": GeminiProvider,
        "openrouter": OpenRouterProvider,
    }
    if provider_name == "openai":
        configured_base_url = str(config.get("base_url") or "").strip()
        return OpenAIProvider(
            model=model_name,
            base_url=settings.openai_base_url.strip() or configured_base_url or None,
        )
    try:
        return providers[provider_name](model=model_name)
    except KeyError as e:
        raise ValueError(f"Unsupported LLM provider: {provider_name}") from e
