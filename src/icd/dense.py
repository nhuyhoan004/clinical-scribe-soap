from __future__ import annotations

import json
import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from threading import RLock
from typing import Any, Protocol, runtime_checkable

from src.config import get_settings
from src.icd.config import load_icd_retrieval_config
from src.icd.index import DEFAULT_CACHE_PATH, ICDCatalogIndex
from src.icd.models import RetrievalHit
from src.icd.views import DENSE_VIEW_SCHEMA_VERSION, derive_dense_views

logger = logging.getLogger(__name__)

DEFAULT_MODEL_IDENTIFIER = "baai/bge-m3"
LOCAL_BGE_MODEL_IDENTIFIER = "BAAI/bge-m3"
EMBEDDING_SCHEMA_VERSION = "openrouter-bge-m3-multiview-float32-v1"
DEFAULT_DENSE_CACHE_PATH = DEFAULT_CACHE_PATH.with_name("icd10_dense_openrouter_bge_multiview.npz")


class DenseBackendUnavailableError(RuntimeError):
    """Raised when the configured semantic dense backend cannot run."""


DenseBackendUnavailable = DenseBackendUnavailableError


@runtime_checkable
class DenseRetrieverStrategy(Protocol):
    backend_name: str

    def retrieve(self, index: ICDCatalogIndex, query: str, top_k: int) -> list[RetrievalHit]: ...


class DenseEmbeddingCache:
    @staticmethod
    def metadata(source_sha256: str, model_identifier: str, embedding_schema_version: str) -> dict[str, str]:
        return {
            "source_sha256": source_sha256,
            "model_identifier": model_identifier,
            "embedding_schema_version": embedding_schema_version,
        }

    @staticmethod
    def is_valid(
        metadata: Mapping[str, Any],
        source_sha256: str,
        model_identifier: str,
        embedding_schema_version: str,
    ) -> bool:
        expected = DenseEmbeddingCache.metadata(source_sha256, model_identifier, embedding_schema_version)
        return all(metadata.get(key) == value for key, value in expected.items())


class DeterministicDenseStub:
    """Explicitly injected dense ranking fixture; never selected by production defaults."""

    backend_name = "deterministic_stub"

    def __init__(self, rankings: Mapping[str, Sequence[str]]):
        self.rankings = {query: tuple(record_ids) for query, record_ids in rankings.items()}

    def retrieve(self, index: ICDCatalogIndex, query: str, top_k: int) -> list[RetrievalHit]:
        if top_k < 1:
            return []
        hits: list[RetrievalHit] = []
        for rank, record_id in enumerate(self.rankings.get(query, ()), start=1):
            if rank > top_k:
                break
            record = index.get(record_id)
            score = 1.0 / rank
            hits.append(
                RetrievalHit(
                    record=record,
                    retrieval_score=score,
                    score_kind="dense",
                    matched_step="deterministic_stub",
                    dense_rank=rank,
                    dense_score=score,
                )
            )
        return hits


class OpenRouterEmbeddingModel:
    """Small synchronous adapter around OpenRouter's OpenAI-compatible API."""

    def __init__(
        self,
        client: Any,
        model_identifier: str,
        provider_routing: Mapping[str, Any] | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ):
        self.client = client
        self.model_identifier = model_identifier
        self.provider_routing = dict(provider_routing or {})
        self.progress_callback = progress_callback
        self.request_count = 0
        self.prompt_tokens = 0
        self.embedding_dimension: int | None = None

    def encode(self, texts, *, batch_size: int, max_length: int):
        del max_length  # Semantic ICD views are already bounded before this API boundary.
        vectors: list[list[float]] = []
        total_texts = len(texts)
        total_batches = math.ceil(total_texts / batch_size) if total_texts else 0
        if self.progress_callback and total_texts:
            self.progress_callback(f"Building embeddings: 0/{total_texts} (batch 0/{total_batches})")
        for offset in range(0, len(texts), batch_size):
            batch = list(texts[offset : offset + batch_size])
            batch_number = offset // batch_size + 1
            started = time.perf_counter()
            logger.debug(
                "Sending embedding batch %d/%d (%d texts, progress %.1f%%)",
                batch_number,
                total_batches,
                len(batch),
                100.0 * offset / total_texts,
            )
            try:
                request: dict[str, Any] = {
                    "model": self.model_identifier,
                    "input": batch,
                    "encoding_format": "float",
                }
                if self.provider_routing:
                    request["extra_body"] = {"provider": self.provider_routing}
                response = self.client.embeddings.create(
                    **request,
                )
            except Exception as exc:
                raise DenseBackendUnavailable(f"OpenRouter embedding request failed: {exc}") from exc
            self.request_count += 1
            usage = getattr(response, "usage", None)
            self.prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
            ordered = sorted(response.data, key=lambda item: int(getattr(item, "index", 0)))
            if len(ordered) != len(batch):
                raise DenseBackendUnavailable("OpenRouter embedding response size does not match request batch")
            batch_vectors = [list(item.embedding) for item in ordered]
            dimensions = {len(vector) for vector in batch_vectors}
            if len(dimensions) != 1 or not dimensions or next(iter(dimensions)) == 0:
                raise DenseBackendUnavailable("OpenRouter returned empty or inconsistent embedding dimensions")
            dimension = next(iter(dimensions))
            if self.embedding_dimension is not None and dimension != self.embedding_dimension:
                raise DenseBackendUnavailable("OpenRouter embedding dimension changed between request batches")
            self.embedding_dimension = dimension
            vectors.extend(batch_vectors)
            if self.progress_callback:
                self.progress_callback(
                    f"Building embeddings: {len(vectors)}/{total_texts} (batch {batch_number}/{total_batches})"
                )
            logger.debug(
                "Completed embedding batch %d/%d in %.2fs (progress %.1f%%, dimension=%d, prompt_tokens=%d)",
                batch_number,
                total_batches,
                time.perf_counter() - started,
                100.0 * len(vectors) / total_texts,
                dimension,
                self.prompt_tokens,
            )
        return vectors


class TransformerDenseRetriever:
    """Lazy BGE-M3 multi-view retriever; defaults to the OpenRouter API."""

    backend_name = "bge_m3"

    def __init__(
        self,
        model_identifier: str | None = None,
        embedding_schema_version: str = EMBEDDING_SCHEMA_VERSION,
        cache_path: str | Path = DEFAULT_DENSE_CACHE_PATH,
        model_factory: Callable[[str], Any] | None = None,
        multi_view: bool | None = None,
        max_length: int | None = None,
        index_batch_size: int | None = None,
        query_batch_size: int | None = None,
        use_fp16: bool | None = None,
        device: str | None = None,
        query_prefix: str | None = None,
        passage_prefix: str | None = None,
        backend: str | None = None,
        api_base_url: str | None = None,
        api_timeout_seconds: float | None = None,
        api_max_retries: int | None = None,
        api_referer: str | None = None,
        api_title: str | None = None,
        api_data_collection: str | None = None,
        api_allow_fallbacks: bool | None = None,
        api_provider_order: Sequence[str] | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ):
        dense_config = load_icd_retrieval_config().dense
        self.backend = backend or dense_config.backend
        self.model_identifier = model_identifier or dense_config.model_identifier
        self.embedding_schema_version = embedding_schema_version
        self.cache_path = Path(cache_path).resolve()
        self.model_factory = model_factory
        self.multi_view = dense_config.multi_view if multi_view is None else multi_view
        self.max_length = max_length or dense_config.max_length
        self.index_batch_size = index_batch_size or dense_config.index_batch_size
        self.query_batch_size = query_batch_size or dense_config.query_batch_size
        self.use_fp16 = dense_config.dtype.casefold() == "float16" if use_fp16 is None else use_fp16
        self.device = device or dense_config.device
        self.api_base_url = api_base_url or dense_config.api_base_url
        self.api_timeout_seconds = api_timeout_seconds or dense_config.api_timeout_seconds
        self.api_max_retries = dense_config.api_max_retries if api_max_retries is None else api_max_retries
        self.api_referer = dense_config.api_referer if api_referer is None else api_referer
        self.api_title = dense_config.api_title if api_title is None else api_title
        self.api_data_collection = (
            dense_config.api_data_collection if api_data_collection is None else api_data_collection
        )
        self.api_allow_fallbacks = (
            dense_config.api_allow_fallbacks if api_allow_fallbacks is None else api_allow_fallbacks
        )
        self.api_provider_order = tuple(
            dense_config.api_provider_order if api_provider_order is None else api_provider_order
        )
        self.progress_callback = progress_callback
        self.is_e5 = "e5" in self.model_identifier.casefold()
        self.query_prefix = "query: " if query_prefix is None and self.is_e5 else (query_prefix or "")
        self.passage_prefix = "passage: " if passage_prefix is None and self.is_e5 else (passage_prefix or "")
        self.view_schema_version = DENSE_VIEW_SCHEMA_VERSION if self.multi_view else "single-view-v1"
        self.backend_name = (
            "openrouter_bge_m3"
            if self.backend == "openrouter" and self.model_identifier == DEFAULT_MODEL_IDENTIFIER
            else "transformer"
        )
        self._model: Any | None = None
        self._lock = RLock()
        self._memory_cache_key: tuple[str, int] | None = None
        self._memory_cache: tuple[Any, Any, Any] | None = None

    def retrieve(self, index: ICDCatalogIndex, query: str, top_k: int) -> list[RetrievalHit]:
        if top_k < 1:
            return []
        records = index.records()
        if not records:
            return []
        model = self._load_model()
        numpy = _load_numpy()
        with self._lock:
            embeddings, record_indices, view_weights = self._load_or_build_embeddings(index, records, model, numpy)
            query_embedding = _encode_model(
                model,
                [self.query_prefix + query],
                batch_size=self.query_batch_size,
                max_length=self.max_length,
            )
        query_vector = _normalize(numpy, numpy.asarray(query_embedding, dtype=numpy.float32)[0])
        if embeddings.ndim != 2 or query_vector.shape[0] != embeddings.shape[1]:
            raise DenseBackendUnavailable("OpenRouter query embedding dimension does not match the catalog cache")
        view_scores = (embeddings @ query_vector) * view_weights
        scores = numpy.full(len(records), -numpy.inf, dtype=numpy.float32)
        numpy.maximum.at(scores, record_indices, view_scores)
        ordered = sorted(
            enumerate(scores),
            key=lambda item: (-float(item[1]), records[item[0]].code, records[item[0]].record_id),
        )[:top_k]
        hits: list[RetrievalHit] = []
        for rank, (record_index, score) in enumerate(ordered, start=1):
            value = float(score)
            hits.append(
                RetrievalHit(
                    record=records[record_index],
                    retrieval_score=value,
                    score_kind="dense",
                    matched_step="transformer",
                    dense_rank=rank,
                    dense_score=value,
                )
            )
        return hits

    def _load_model(self) -> Any:
        with self._lock:
            if self._model is not None:
                return self._model
            factory = self.model_factory
            if factory is None:
                if self.backend == "openrouter":
                    factory = self._load_openrouter_model
                elif self.is_e5:
                    factory = self._load_sentence_transformer_model
                else:
                    factory = self._load_bge_model
            try:
                self._model = factory(self.model_identifier)
            except DenseBackendUnavailable:
                raise
            except Exception as exc:
                raise DenseBackendUnavailable(
                    f"Transformer dense backend unavailable for {self.model_identifier}: {exc}"
                ) from exc
            return self._model

    def prebuild(self, index: ICDCatalogIndex) -> dict[str, Any]:
        records = index.records()
        if not records:
            return {"record_count": 0, "view_count": 0, "cache_path": str(self.cache_path)}
        model = self._load_model()
        numpy = _load_numpy()
        with self._lock:
            embeddings, _, _ = self._load_or_build_embeddings(index, records, model, numpy)
        return {
            "record_count": len(records),
            "view_count": int(embeddings.shape[0]),
            "embedding_dimension": int(embeddings.shape[1]),
            "model_identifier": self.model_identifier,
            "backend": self.backend,
            "view_schema_version": self.view_schema_version,
            "dtype": str(embeddings.dtype),
            "cache_path": str(self.cache_path),
            "cache_size_bytes": self.cache_path.stat().st_size if self.cache_path.exists() else 0,
            "api_request_count": int(getattr(model, "request_count", 0)),
            "api_prompt_tokens": int(getattr(model, "prompt_tokens", 0)),
        }

    def _load_openrouter_model(self, model_identifier: str):
        return _load_openrouter_embedding_model(
            model_identifier,
            base_url=self.api_base_url,
            timeout_seconds=self.api_timeout_seconds,
            max_retries=self.api_max_retries,
            referer=self.api_referer,
            title=self.api_title,
            data_collection=self.api_data_collection,
            allow_fallbacks=self.api_allow_fallbacks,
            provider_order=self.api_provider_order,
            progress_callback=self.progress_callback,
        )

    def _load_bge_model(self, model_identifier: str):
        return _load_bge_m3(model_identifier, use_fp16=self.use_fp16, device=self.device)

    def _load_sentence_transformer_model(self, model_identifier: str):
        return _load_sentence_transformer(
            model_identifier,
            device=self.device,
            max_length=self.max_length,
        )

    def _load_or_build_embeddings(self, index, records, model, numpy):
        metadata_path = self.cache_path.with_suffix(self.cache_path.suffix + ".json")
        catalog_fingerprint = "|".join(
            (
                str(index.metadata["source_sha256"]),
                str(index.metadata.get("retrieval_config_sha256", "missing")),
                str(index.metadata.get("index_schema_version", "unknown")),
                self.backend,
                self.api_base_url if self.backend == "openrouter" else self.device,
                json.dumps(
                    {
                        "data_collection": self.api_data_collection,
                        "allow_fallbacks": self.api_allow_fallbacks,
                        "order": self.api_provider_order,
                    },
                    sort_keys=True,
                )
                if self.backend == "openrouter"
                else "local",
                self.view_schema_version,
                str(self.max_length),
                "fp16" if self.use_fp16 else "fp32",
                self.query_prefix,
                self.passage_prefix,
            )
        )
        expected = DenseEmbeddingCache.metadata(
            catalog_fingerprint,
            self.model_identifier,
            self.embedding_schema_version,
        )
        memory_key = (catalog_fingerprint, len(records))
        if self._memory_cache_key == memory_key and self._memory_cache is not None:
            logger.debug("Using in-memory dense embedding cache")
            return self._memory_cache
        if self.cache_path.exists() and metadata_path.exists():
            logger.debug("Checking dense embedding cache: %s", self.cache_path)
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if DenseEmbeddingCache.is_valid(
                    metadata,
                    expected["source_sha256"],
                    expected["model_identifier"],
                    expected["embedding_schema_version"],
                ):
                    with numpy.load(self.cache_path, allow_pickle=False) as loaded:
                        embeddings = numpy.asarray(loaded["embeddings"], dtype=numpy.float32)
                        record_indices = numpy.asarray(loaded["record_indices"], dtype=numpy.int32)
                        view_type_ids = numpy.asarray(loaded["view_type_ids"], dtype=numpy.uint8)
                    if (
                        embeddings.shape[0] == record_indices.shape[0] == view_type_ids.shape[0]
                        and record_indices.size
                        and int(record_indices.max()) < len(records)
                    ):
                        result = embeddings, record_indices, _view_weights(numpy, view_type_ids)
                        self._memory_cache_key = memory_key
                        self._memory_cache = result
                        logger.info(
                            "Using valid dense embedding cache: %s (%d vectors)",
                            self.cache_path,
                            embeddings.shape[0],
                        )
                        if self.progress_callback:
                            self.progress_callback(f"Loaded dense embedding cache: {embeddings.shape[0]} vectors")
                        return result
                logger.debug("Dense embedding cache metadata is stale; rebuilding")
            except (OSError, ValueError, KeyError) as exc:
                logger.warning("Cannot read dense embedding cache; rebuilding: %s", exc)

        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        texts: list[str] = []
        record_indices_list: list[int] = []
        view_type_ids_list: list[int] = []
        for record_index, record in enumerate(records):
            views = (
                derive_dense_views(record)
                if self.multi_view
                # Preserve the legacy one-record/one-search_text document for
                # E5-vs-BGE and single-vs-multi-view ablations.
                else ((record.search_text, 0),)
            )
            for view in views:
                if self.multi_view:
                    text = view.text
                    view_type_id = view.view_type_id
                else:
                    text, view_type_id = view
                texts.append(self.passage_prefix + text)
                record_indices_list.append(record_index)
                view_type_ids_list.append(view_type_id)
        logger.info(
            "Building dense embeddings: records=%d, views=%d, backend=%s, model=%s, batch_size=%d",
            len(records),
            len(texts),
            self.backend,
            self.model_identifier,
            self.index_batch_size,
        )
        embeddings = numpy.asarray(
            _encode_model(
                model,
                texts,
                batch_size=self.index_batch_size,
                max_length=self.max_length,
            ),
            dtype=numpy.float32,
        )
        if embeddings.ndim != 2 or embeddings.shape[0] != len(texts):
            raise DenseBackendUnavailable("Dense embedding response shape does not match catalog semantic views")
        embeddings = _normalize_rows(numpy, embeddings).astype(numpy.float32, copy=False)
        record_indices = numpy.asarray(record_indices_list, dtype=numpy.int32)
        view_type_ids = numpy.asarray(view_type_ids_list, dtype=numpy.uint8)
        temporary = self.cache_path.with_name(self.cache_path.name + ".tmp")
        temporary_metadata = metadata_path.with_name(metadata_path.name + ".tmp")
        if temporary.exists():
            temporary.unlink()
        if temporary_metadata.exists():
            temporary_metadata.unlink()
        with temporary.open("wb") as handle:
            numpy.savez_compressed(
                handle,
                embeddings=embeddings,
                record_indices=record_indices,
                view_type_ids=view_type_ids,
            )
        cache_metadata = {
            **expected,
            "view_schema_version": self.view_schema_version,
            "view_count": len(texts),
            "record_count": len(records),
            "dtype": "float32",
        }
        temporary_metadata.write_text(json.dumps(cache_metadata, sort_keys=True), encoding="utf-8")
        temporary.replace(self.cache_path)
        temporary_metadata.replace(metadata_path)
        logger.info(
            "Saved dense embedding cache: %s (%d vectors, dimension=%d)",
            self.cache_path,
            embeddings.shape[0],
            embeddings.shape[1],
        )
        result = embeddings, record_indices, _view_weights(numpy, view_type_ids)
        self._memory_cache_key = memory_key
        self._memory_cache = result
        return result


def _load_bge_m3(model_identifier: str, *, use_fp16: bool, device: str):
    try:
        from FlagEmbedding import BGEM3FlagModel
    except Exception as exc:
        raise DenseBackendUnavailable(f"FlagEmbedding unavailable: {exc}") from exc
    try:
        local_identifier = (
            LOCAL_BGE_MODEL_IDENTIFIER
            if model_identifier.casefold() == DEFAULT_MODEL_IDENTIFIER.casefold()
            else model_identifier
        )
        return BGEM3FlagModel(local_identifier, use_fp16=use_fp16, devices=device)
    except Exception as exc:
        raise DenseBackendUnavailable(f"BGE-M3 model unavailable: {exc}") from exc


def _load_openrouter_embedding_model(
    model_identifier: str,
    *,
    base_url: str,
    timeout_seconds: float,
    max_retries: int,
    referer: str,
    title: str,
    data_collection: str,
    allow_fallbacks: bool,
    provider_order: Sequence[str],
    progress_callback: Callable[[str], None] | None = None,
) -> OpenRouterEmbeddingModel:
    settings = get_settings()
    if not settings.openrouter_api_key:
        raise DenseBackendUnavailable("OPENROUTER_API_KEY is not configured")
    try:
        from openai import OpenAI
    except Exception as exc:
        raise DenseBackendUnavailable(f"OpenAI SDK unavailable for OpenRouter: {exc}") from exc
    headers = {}
    if referer:
        headers["HTTP-Referer"] = referer
    if title:
        headers["X-Title"] = title
    try:
        client = OpenAI(
            api_key=settings.openrouter_api_key,
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            max_retries=max_retries,
            default_headers=headers or None,
        )
    except Exception as exc:
        raise DenseBackendUnavailable(f"Cannot initialize OpenRouter embeddings client: {exc}") from exc
    provider_routing: dict[str, Any] = {
        "data_collection": data_collection,
        "allow_fallbacks": allow_fallbacks,
    }
    if provider_order:
        provider_routing["order"] = list(provider_order)
    return OpenRouterEmbeddingModel(
        client,
        model_identifier,
        provider_routing,
        progress_callback=progress_callback,
    )


def _load_sentence_transformer(model_identifier: str, *, device: str, max_length: int):
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:
        raise DenseBackendUnavailable(f"sentence-transformers unavailable: {exc}") from exc
    try:
        model = SentenceTransformer(model_identifier, device=device)
        model.max_seq_length = max_length
        return model
    except Exception as exc:
        raise DenseBackendUnavailable(f"E5 model unavailable: {exc}") from exc


def _encode_model(model, texts, *, batch_size: int, max_length: int):
    try:
        output = model.encode(texts, batch_size=batch_size, max_length=max_length)
    except TypeError:
        output = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
    if isinstance(output, Mapping):
        vectors = output.get("dense_vecs")
        if vectors is None:
            raise DenseBackendUnavailable("BGE-M3 encode output does not contain dense_vecs")
        return vectors
    return output


def _load_numpy():
    try:
        import numpy
    except Exception as exc:
        raise DenseBackendUnavailable(f"NumPy unavailable for Transformer dense retrieval: {exc}") from exc
    return numpy


def _normalize(numpy, vector):
    norm = numpy.linalg.norm(vector)
    return vector if norm == 0 else vector / norm


def _normalize_rows(numpy, matrix):
    norms = numpy.linalg.norm(matrix, axis=1, keepdims=True)
    return numpy.divide(matrix, norms, out=numpy.zeros_like(matrix), where=norms != 0)


def _view_weights(numpy, view_type_ids):
    return numpy.where(view_type_ids == 2, numpy.float32(0.9), numpy.float32(1.0))


BGEM3DenseRetriever = TransformerDenseRetriever


@lru_cache(maxsize=1)
def get_default_dense_retriever() -> DenseRetrieverStrategy:
    """Return pgvector retrieval; catalog embeddings are never built in requests."""
    from src.icd.postgres_dense import PgVectorDenseRetriever

    return PgVectorDenseRetriever()
