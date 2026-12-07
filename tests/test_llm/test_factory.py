import pytest

from src.llm.factory import get_llm_provider
from src.llm.providers.gemini import GeminiProvider
from src.llm.providers.groq import GroqProvider
from src.llm.providers.openai import OpenAIProvider
from src.llm.providers.openrouter import OpenRouterProvider


@pytest.mark.parametrize(
    ("name", "provider_type"),
    [
        ("groq", GroqProvider),
        ("gemini", GeminiProvider),
        ("openai", OpenAIProvider),
        ("openrouter", OpenRouterProvider),
    ],
)
def test_selects_provider_by_name(name, provider_type):
    provider = get_llm_provider(provider=name, model="test-model")

    assert isinstance(provider, provider_type)
    assert provider.model == "test-model"


def test_rejects_unknown_provider():
    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        get_llm_provider(provider="anthropic", model="test-model")


def test_selects_provider_from_json_config(tmp_path):
    path = tmp_path / "llm.json"
    path.write_text('{"provider": "openrouter", "model": "openai/gpt-4o-mini"}', encoding="utf-8")

    provider = get_llm_provider(config_path=path)

    assert isinstance(provider, OpenRouterProvider)
    assert provider.model == "openai/gpt-4o-mini"


def test_selects_provider_from_yaml_config(tmp_path):
    path = tmp_path / "llm.yaml"
    path.write_text("provider: groq\nmodel: llama-3.3-70b-versatile\n", encoding="utf-8")

    provider = get_llm_provider(config_path=path)

    assert isinstance(provider, GroqProvider)
    assert provider.model == "llama-3.3-70b-versatile"


def test_openai_provider_uses_configured_compatible_base_url(tmp_path, monkeypatch):
    path = tmp_path / "llm.yaml"
    path.write_text(
        "provider: openai\nmodel: gpt-4o-mini\nbase_url: https://api.shopaikey.com/v1/\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    provider = get_llm_provider(config_path=path)

    assert isinstance(provider, OpenAIProvider)
    assert provider.model == "gpt-4o-mini"
    assert provider.base_url == "https://api.shopaikey.com/v1"
