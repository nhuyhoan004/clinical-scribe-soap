from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Giá trị mặc định chỉ dùng cho máy dev. Nếu nó lọt ra production thì bất kỳ ai
# đọc repo cũng ký được access token hợp lệ, nên `Settings` chặn cứng ở dưới.
DEV_JWT_SECRET_KEY = "dev-insecure-secret-change-me-min-32-bytes"
SECRET_MOUNT_DIR = Path("/run/secrets")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # App
    app_name: str = "Clinical Scribe SOAP"
    app_env: Literal["development", "production", "test"] = "development"
    app_port: int = Field(default=8000, ge=1, le=65535)
    app_host: str = "0.0.0.0"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: str = "http://localhost:3000"

    # LLM
    llm_config_path: str = "config/llm.yaml"
    llm_provider: Literal["groq", "gemini", "openai", "openrouter"] = "openai"
    llm_model: str = "gpt-4o-mini"
    openai_api_key: str = ""
    groq_api_key: str = ""
    gemini_api_key: str = ""
    openrouter_api_key: str = ""
    gemini_base_url: str = ""
    openai_base_url: str = ""
    model_name: str = "gpt-4o-mini"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_workflow_timeout_seconds: float = Field(default=180.0, gt=0)
    llm_retries: int = Field(default=1, ge=0, le=5)
    llm_fallback_provider: Literal["groq", "gemini", "openai", "openrouter"] | None = None
    llm_fallback_model: str = ""
    llm_usage_log_dir: str = "logs"
    llm_input_cost_per_1k: float = Field(default=0.0, ge=0.0)
    llm_output_cost_per_1k: float = Field(default=0.0, ge=0.0)
    guardrail_mode: Literal["enforce", "observe"] = "enforce"
    guardrail_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    guardrail_max_tokens: int = Field(default=256, ge=64, le=512)

    # SOAP template/few-shot dense retrieval via OpenRouter embeddings.
    # It shares OPENROUTER_API_KEY and falls back to lexical retrieval on errors.
    soap_retrieval_model: str = "baai/bge-m3"
    soap_retrieval_timeout_seconds: float = Field(default=8.0, gt=0, le=30)
    soap_retrieval_retries: int = Field(default=0, ge=0, le=2)

    # Unified speech-to-text module. Audio never goes through LLMGateway: Gemini
    # file transcription owns word timestamps + speaker diarization, while the
    # Gemini Live adapter provides the independent realtime preview.
    stt_model: str = "gemini-3.5-transcribe"
    stt_language: str = "vi-VN"
    stt_timeout_seconds: float = Field(default=120.0, gt=0)
    stt_max_transcript_chars: int = Field(default=50000, ge=5000, le=500000)
    stt_max_upload_bytes: int = Field(default=100 * 1024 * 1024, ge=1024, le=1024 * 1024 * 1024)
    stt_max_audio_minutes: int = Field(default=120, ge=1, le=480)
    stt_chunk_minutes: int = Field(default=20, ge=1, le=29)
    stt_chunk_overlap_ms: int = Field(default=750, ge=0, le=5000)
    stt_job_poll_seconds: float = Field(default=0.5, gt=0, le=10)
    stt_job_lease_seconds: int = Field(default=900, ge=30, le=7200)
    stt_utterance_pause_ms: int = Field(default=900, ge=100, le=5000)
    stt_realtime_enabled: bool = True
    stt_realtime_model: str = "gemini-3.5-transcribe-live"
    stt_realtime_language: str = "vi-VN"
    stt_realtime_api_base: str = "https://generativelanguage.googleapis.com/v1beta"
    stt_realtime_websocket_url: str = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
    )
    stt_realtime_token_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    stt_realtime_token_lifetime_seconds: int = Field(default=720, ge=600, le=1200)
    stt_realtime_new_session_seconds: int = Field(default=120, ge=30, le=300)
    stt_realtime_rotate_seconds: int = Field(default=510, ge=300, le=540)
    stt_realtime_vocabulary_path: str = "config/stt_medical_vocabulary.json"
    # Google cho phép 1.000 mục nhưng khuyến nghị khoảng 100 mục để bias tập
    # trung. Khóa trần ở 100 để một hint động không làm giảm chất lượng chung.
    stt_realtime_max_vocabulary_terms: int = Field(default=100, ge=1, le=100)
    speaker_classifier_model: str = ""
    speaker_classifier_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    speaker_classifier_max_tokens: int = Field(default=512, ge=128, le=2048)
    speaker_classifier_max_segments: int = Field(default=30, ge=8, le=100)
    speaker_classifier_max_input_chars: int = Field(default=12000, ge=2000, le=50000)

    # Review profile (experiment switch). `strict` is the established behaviour and
    # the shipped default: reviewable conditions/allergies/new prescriptions stay out
    # of the draft and are raised as checklist items. `minimal` keeps them inside the
    # draft with a review marker and only asks about a missing Assessment/Plan.
    # A note always renders with the profile it was generated under.
    review_profile: Literal["strict", "minimal"] = "strict"
    completeness_template_path_minimal: str = "general_outpatient_minimal.json"

    # Transcript normalization (BL-014)
    transcript_normalization_config_path: str = "config/transcript_normalization.yaml"

    # ICD retrieval
    icd_retrieval_config_path: str = "config/icd_retrieval.yaml"
    icd_final_top_k: int = Field(default=10, ge=1, le=50)
    icd_embedding_provider: Literal["openrouter", "local"] | None = None
    icd_embedding_model: str | None = None
    icd_embedding_dimension: int | None = Field(default=None, ge=1)
    icd_embedding_batch_size: int | None = Field(default=None, ge=1)
    icd_embedding_timeout_seconds: float | None = Field(default=None, gt=0)
    icd_dense_statement_timeout_ms: int | None = Field(default=None, ge=100, le=30000)

    # Original uploaded transcripts contain PHI and must live outside the repo.
    transcript_upload_dir: str = "/var/lib/cna/transcript-uploads"

    # Database
    database_url: str = "postgresql+psycopg://clinical:clinical@postgres:5432/clinical_notes"

    # Vector Store
    chroma_persist_dir: str = "./data/chroma"

    # Auth (BL-004)
    jwt_secret_key: str = DEV_JWT_SECRET_KEY
    jwt_algorithm: Literal["HS256"] = "HS256"
    # Access token ngắn hạn: bị lộ thì cửa sổ khai thác nhỏ. Đổi lại phía FE
    # phải tự refresh — xem `frontend/index.html`.
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_ttl_days: int = Field(default=7, ge=1, le=90)
    # AC BL-004: sai 5 lần -> khoá tạm 5 phút.
    login_max_failed_attempts: int = Field(default=5, ge=1, le=50)
    login_lockout_minutes: int = Field(default=5, ge=1, le=1440)

    # Audit (BL-061)
    # Khoá HMAC ký từng dòng `audit_logs`. Để trống thì suy ra từ
    # `jwt_secret_key` — vẫn nằm ngoài CSDL, nên quyền ghi Postgres không đủ để
    # nguỵ tạo một dòng nhật ký. Đặt riêng khi muốn xoay vòng độc lập với JWT.
    audit_hmac_secret: str = ""

    @field_validator("llm_fallback_provider", mode="before")
    @classmethod
    def _empty_fallback_provider_means_disabled(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _reject_dev_secret_in_production(self) -> "Settings":
        if self.app_env == "production" and self.jwt_secret_key == DEV_JWT_SECRET_KEY:
            raise ValueError("JWT_SECRET_KEY phải được đặt riêng khi APP_ENV=production")
        if self.app_env == "production" and self.guardrail_mode != "enforce":
            raise ValueError("GUARDRAIL_MODE must be 'enforce' when APP_ENV=production")
        if self.app_env == "production" and not self.gemini_api_key.strip():
            raise ValueError("GEMINI_API_KEY phải được đặt khi APP_ENV=production để chạy realtime và final STT")
        return self


@lru_cache
def get_settings() -> Settings:
    # Pydantic maps fields only to their names in this fixed,
    # orchestrator-managed read-only mount. No environment variable can select a path.
    secrets_dir = SECRET_MOUNT_DIR if SECRET_MOUNT_DIR.is_dir() else None
    return Settings(_secrets_dir=secrets_dir)
