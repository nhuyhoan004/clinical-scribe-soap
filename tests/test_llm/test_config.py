import pytest
from pydantic import ValidationError

from src.config import Settings


def test_llm_temperature_defaults_to_zero():
    settings = Settings(_env_file=None)

    assert settings.llm_temperature == 0.0


def test_icd_final_top_k_defaults_to_ten():
    settings = Settings(_env_file=None)

    assert settings.icd_final_top_k == 10


def test_stt_defaults_to_gemini():
    settings = Settings(_env_file=None)

    assert settings.stt_model == "gemini-3.5-transcribe"
    assert settings.stt_language == "vi-VN"


def test_gemini_base_url_uses_the_canonical_environment_name(monkeypatch):
    monkeypatch.setenv("GEMINI_BASE_URL", "https://gemini.example.test")

    settings = Settings(_env_file=None)

    assert settings.gemini_base_url == "https://gemini.example.test"


def test_empty_fallback_provider_disables_fallback():
    settings = Settings(_env_file=None, llm_fallback_provider="")

    assert settings.llm_fallback_provider is None


def test_unknown_fallback_provider_is_still_rejected():
    with pytest.raises(ValidationError, match="llm_fallback_provider"):
        Settings(_env_file=None, llm_fallback_provider="unknown")


def test_production_requires_guardrail_enforcement():
    with pytest.raises(ValidationError, match="GUARDRAIL_MODE"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="production-secret-that-is-long-and-unique",
            guardrail_mode="observe",
        )


def test_production_requires_gemini_for_realtime_and_final_stt():
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="production-secret-that-is-long-and-unique",
            guardrail_mode="enforce",
            gemini_api_key="",
        )


def test_secret_mount_loads_only_matching_setting_name(tmp_path, monkeypatch):
    secret_root = tmp_path / "secrets"
    secret_root.mkdir()
    secret_file = secret_root / "openai_api_key"
    secret_file.write_text("test-secret\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    settings = Settings(_env_file=None, _secrets_dir=secret_root)

    assert settings.openai_api_key == "test-secret"


def test_legacy_secret_file_environment_cannot_select_arbitrary_path(tmp_path, monkeypatch):
    secret_root = tmp_path / "secrets"
    secret_root.mkdir()
    outside = tmp_path / "openai_api_key"
    outside.write_text("must-not-be-read", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(outside))

    settings = Settings(_env_file=None, _secrets_dir=secret_root)

    assert settings.openai_api_key == ""


def test_secret_mount_does_not_cross_load_setting_names(tmp_path, monkeypatch):
    secret_root = tmp_path / "secrets"
    secret_root.mkdir()
    other_secret = secret_root / "jwt_secret_key"
    other_secret.write_text("dedicated-jwt-secret", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    settings = Settings(_env_file=None, _secrets_dir=secret_root)

    assert settings.openai_api_key == ""
    assert settings.jwt_secret_key == "dedicated-jwt-secret"
