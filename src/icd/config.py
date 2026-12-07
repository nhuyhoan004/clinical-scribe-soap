from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from src.config import get_settings


class _ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ICDDenseConfig(_ConfigModel):
    backend: Literal["openrouter", "local"] = "openrouter"
    model_identifier: str = "baai/bge-m3"
    api_base_url: str = "https://openrouter.ai/api/v1"
    api_timeout_seconds: float = Field(default=30.0, gt=0)
    api_max_retries: int = Field(default=2, ge=0, le=5)
    api_referer: str = ""
    api_title: str = "Clinical Scribe ICD RAG"
    api_data_collection: Literal["deny", "allow"] = "deny"
    api_allow_fallbacks: bool = False
    api_provider_order: list[str] = Field(default_factory=list)
    # Chỉ dùng cho benchmark/local fallback khi backend=local.
    device: str = "cpu"
    dtype: Literal["float16", "float32"] = "float32"
    max_length: int = Field(default=256, ge=16, le=8192)
    index_batch_size: int = Field(default=32, ge=1)
    query_batch_size: int = Field(default=1, ge=1)
    multi_view: bool = True
    embedding_dimension: int = Field(default=1024, ge=1)
    statement_timeout_ms: int = Field(default=1000, ge=100, le=30000)


class ICDQueryFallbackConfig(_ConfigModel):
    enabled: bool = True
    timeout_seconds: float = Field(default=20.0, gt=0)
    retries: int = Field(default=0, ge=0, le=2)


class ICDRetrievalConfig(_ConfigModel):
    dense: ICDDenseConfig = Field(default_factory=ICDDenseConfig)
    query_fallback: ICDQueryFallbackConfig = Field(default_factory=ICDQueryFallbackConfig)


@lru_cache(maxsize=4)
def load_icd_retrieval_config(path: str | Path | None = None) -> ICDRetrievalConfig:
    settings = get_settings()
    config_path = Path(path or settings.icd_retrieval_config_path)
    if not config_path.exists():
        payload = {}
    else:
        payload = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    dense = dict(payload.get("dense") or {})
    overrides = {
        "backend": settings.icd_embedding_provider,
        "model_identifier": settings.icd_embedding_model,
        "embedding_dimension": settings.icd_embedding_dimension,
        "index_batch_size": settings.icd_embedding_batch_size,
        "api_timeout_seconds": settings.icd_embedding_timeout_seconds,
        "statement_timeout_ms": settings.icd_dense_statement_timeout_ms,
    }
    dense.update({key: value for key, value in overrides.items() if value is not None})
    payload["dense"] = dense
    return ICDRetrievalConfig.model_validate(payload)
