"""Dynamic specialty-template and grounded few-shot retrieval for SOAP rendering.

The retriever reads only the canonical, non-recursive catalog under
``templates/soap/fewshots``. It is independent from the SOAP composer so
callers can build prompts without making retrieval a hard dependency of
deterministic note generation.
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any, Literal, Protocol

from src.config import get_settings
from src.extraction.models import ClinicalFact
from src.icd.dense import DenseBackendUnavailable, OpenRouterEmbeddingModel
from src.soap.models import SOAPRenderContext
from src.soap.template import (
    DEFAULT_FEW_SHOT_DIRECTORY,
    FewShotExample,
    SOAPFewShotError,
    SOAPFewShotRegistry,
    SOAPTemplateRegistry,
)

DEFAULT_DENSE_MODEL_ID = "baai/bge-m3"
DEFAULT_DENSE_MODEL = DEFAULT_DENSE_MODEL_ID
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
GENERAL_TEMPLATE_ID = "general_internal_medicine"
PEDIATRIC_TEMPLATE_ID = "pediatrics"
SOAP_LONG_SECTION_ORDER = ("subjective", "objective", "assessment", "plan")
SOAP_SHORT_SECTION_ORDER = ("S", "O", "A", "P")

RetrievalMode = Literal["hybrid", "lexical", "lexical_fallback", "not_available"]
ExampleSource = Literal["synthetic", "aci_benchmark"]

_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


class SOAPRetrievalError(ValueError):
    """Raised when templates cannot be selected safely."""


class DenseEncoder(Protocol):
    """Minimal injection boundary used by the retriever and deterministic tests."""

    def encode(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """Return one dense vector for each input text."""


class TemplateRegistry(Protocol):
    """Structural boundary retained across template-registry implementations."""

    def load_all(self) -> Mapping[str, Any]:
        """Return templates indexed by their stable template id."""


class OpenRouterBGEEncoder:
    """Lazy BGE-M3 encoder using the existing OpenRouter API key.

    The encoder makes no network request until ``encode`` is first called. Any
    missing key, client error, timeout, or malformed response is surfaced to
    ``DynamicSOAPRetriever``, which safely switches the complete request to its
    lexical retrieval path.
    """

    def __init__(
        self,
        model_name: str | None = None,
        *,
        base_url: str = DEFAULT_OPENROUTER_BASE_URL,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        batch_size: int = 32,
        client_factory: Any | None = None,
    ) -> None:
        settings = get_settings()
        self.model_name = (model_name or settings.soap_retrieval_model).strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = settings.soap_retrieval_timeout_seconds if timeout_seconds is None else timeout_seconds
        self.max_retries = settings.soap_retrieval_retries if max_retries is None else max_retries
        self.batch_size = batch_size
        self.client_factory = client_factory
        self._model: OpenRouterEmbeddingModel | None = None
        self._lock = Lock()
        if not self.model_name:
            raise ValueError("SOAP retrieval model cannot be empty")
        if self.timeout_seconds <= 0:
            raise ValueError("SOAP retrieval timeout must be positive")
        if self.max_retries < 0:
            raise ValueError("SOAP retrieval retries cannot be negative")
        if self.batch_size <= 0:
            raise ValueError("SOAP retrieval batch size must be positive")

    def encode(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        if not texts:
            return []
        with self._lock:
            if self._model is None:
                self._model = self._build_model()
            return self._model.encode(
                list(texts),
                batch_size=self.batch_size,
                max_length=8_192,
            )

    def _build_model(self) -> OpenRouterEmbeddingModel:
        settings = get_settings()
        if not settings.openrouter_api_key:
            raise DenseBackendUnavailable("OPENROUTER_API_KEY is not configured")
        try:
            if self.client_factory is None:
                from openai import OpenAI

                client_factory = OpenAI
            else:
                client_factory = self.client_factory
            client = client_factory(
                api_key=settings.openrouter_api_key,
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                max_retries=self.max_retries,
                default_headers={"X-Title": "Clinical Scribe SOAP Retrieval"},
            )
        except Exception as exc:
            raise DenseBackendUnavailable(f"Cannot initialize OpenRouter SOAP embeddings client: {exc}") from exc
        return OpenRouterEmbeddingModel(
            client,
            self.model_name,
            {
                "data_collection": "deny",
                "allow_fallbacks": False,
            },
        )


@dataclass(frozen=True, slots=True)
class RetrievalScore:
    """Auditable lexical, dense, and effective score for one candidate."""

    lexical: float
    dense: float | None
    combined: float

    def as_dict(self) -> dict[str, float | None]:
        return {
            "lexical": round(self.lexical, 6),
            "dense": None if self.dense is None else round(self.dense, 6),
            "combined": round(self.combined, 6),
        }


@dataclass(frozen=True, slots=True)
class RetrievedSOAPExample:
    """Prompt-ready SOAP example from a template or the ACI train corpus."""

    example_id: str
    source: ExampleSource
    input_text: str
    output: Mapping[str, str]
    score: RetrievalScore | None = None

    def render(self) -> str:
        sections = "\n".join(f"{code} — {self.output[code]}" for code in SOAP_SHORT_SECTION_ORDER)
        return f"VÍ DỤ {self.example_id} ({self.source})\nINPUT\n{self.input_text.strip()}\nOUTPUT\n{sections}"


@dataclass(frozen=True, slots=True)
class SOAPRetrievalMetadata:
    """Selection details persisted with the generated SOAP note."""

    template_id: str
    template_version: str
    retrieval_mode: RetrievalMode
    template_retrieval_mode: RetrievalMode
    few_shot_retrieval_mode: RetrievalMode
    template_scores: Mapping[str, RetrievalScore]
    benchmark_scores: Mapping[str, RetrievalScore]
    selected_example_ids: tuple[str, ...]
    selection_reason: str
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "template_version": self.template_version,
            "retrieval_mode": self.retrieval_mode,
            "template_retrieval_mode": self.template_retrieval_mode,
            "few_shot_retrieval_mode": self.few_shot_retrieval_mode,
            "template_scores": {key: value.as_dict() for key, value in self.template_scores.items()},
            "benchmark_scores": {key: value.as_dict() for key, value in self.benchmark_scores.items()},
            "selected_example_ids": list(self.selected_example_ids),
            "selection_reason": self.selection_reason,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class SOAPRetrievalResult:
    """Selected template and at most two complete prompt examples."""

    template: Any
    query: str
    examples: tuple[RetrievedSOAPExample, ...]
    metadata: SOAPRetrievalMetadata

    @property
    def few_shot_text(self) -> str:
        return "\n\n".join(example.render() for example in self.examples)

    @property
    def selected_example_ids(self) -> tuple[str, ...]:
        return self.metadata.selected_example_ids


class DynamicSOAPRetriever:
    """Select a specialty template and bounded synthetic + catalog examples."""

    def __init__(
        self,
        *,
        template_registry: TemplateRegistry | None = None,
        few_shot_registry: SOAPFewShotRegistry | None = None,
        few_shot_directory: str | Path = DEFAULT_FEW_SHOT_DIRECTORY,
        dense_encoder: DenseEncoder | None = None,
        dense_model_name: str | None = None,
        enable_dense: bool = True,
        dense_weight: float = 0.7,
        lexical_weight: float = 0.3,
        specialty_threshold: float = 0.45,
        specialty_margin: float = 0.05,
        max_examples_chars: int = 24_000,
        dense_retry_cooldown_seconds: float = 30.0,
    ) -> None:
        if not math.isclose(dense_weight + lexical_weight, 1.0, abs_tol=1e-9):
            raise ValueError("dense_weight and lexical_weight must sum to 1")
        if min(dense_weight, lexical_weight, specialty_threshold, specialty_margin) < 0:
            raise ValueError("retrieval weights, threshold, and margin cannot be negative")
        if max_examples_chars <= 0:
            raise ValueError("max_examples_chars must be positive")
        if dense_retry_cooldown_seconds < 0:
            raise ValueError("dense_retry_cooldown_seconds cannot be negative")

        self.template_registry = template_registry or SOAPTemplateRegistry()
        self.few_shot_registry = few_shot_registry or SOAPFewShotRegistry(few_shot_directory)
        self.enable_dense = enable_dense
        self.dense_encoder = dense_encoder or OpenRouterBGEEncoder(dense_model_name)
        self.dense_weight = dense_weight
        self.lexical_weight = lexical_weight
        self.specialty_threshold = specialty_threshold
        self.specialty_margin = specialty_margin
        self.max_examples_chars = max_examples_chars
        self.dense_retry_cooldown_seconds = dense_retry_cooldown_seconds
        self._dense_failure: str | None = None
        self._dense_retry_after = 0.0
        self._dense_document_cache: dict[
            tuple[tuple[str, str], ...],
            tuple[Sequence[float], ...],
        ] = {}
        self._dense_query_cache: dict[str, Sequence[float]] = {}
        self._dense_cache_lock = Lock()

    def retrieve(
        self,
        facts: Sequence[ClinicalFact],
        context: SOAPRenderContext | None = None,
        *,
        exclude_case_id: str | None = None,
    ) -> SOAPRetrievalResult:
        """Return one template, one synthetic example, and at most one catalog example."""
        context = context or SOAPRenderContext()
        effective_exclude_id = (exclude_case_id or context.exclude_case_id or "").strip() or None
        query = build_grounded_retrieval_query(facts, context)
        warnings: list[str] = []

        try:
            templates = dict(self.template_registry.load_all())
        except Exception as exc:
            raise SOAPRetrievalError(f"SOAP template registry is unavailable: {exc}") from exc
        if GENERAL_TEMPLATE_ID not in templates:
            raise SOAPRetrievalError(f"Required general fallback template is missing: {GENERAL_TEMPLATE_ID}")

        template_documents = {
            template_id: _template_search_text(template) for template_id, template in templates.items()
        }
        template_scores, template_mode, score_warnings = self._score_documents(query, template_documents)
        warnings.extend(score_warnings)
        selected_template_id, selection_reason = self._select_template(
            templates,
            template_scores,
            context,
        )
        template = templates[selected_template_id]

        selected_examples: list[RetrievedSOAPExample] = []
        synthetic = _select_synthetic_example(template)
        if synthetic is not None:
            synthetic_rendered = synthetic.render()
            if len(synthetic_rendered) <= self.max_examples_chars:
                selected_examples.append(synthetic)
            else:
                warnings.append(
                    f"Synthetic example {synthetic.example_id} exceeds the {self.max_examples_chars}-character budget"
                )

        benchmark_scores: dict[str, RetrievalScore] = {}
        few_shot_mode: RetrievalMode = "not_available"
        catalog_examples: tuple[FewShotExample, ...] = ()
        if query.strip():
            try:
                catalog_examples = tuple(
                    example
                    for example in self.few_shot_registry.load_all().values()
                    if example.metadata is not None and example.metadata.source_case_id != effective_exclude_id
                )
            except (SOAPFewShotError, OSError) as exc:
                warnings.append(f"SOAP few-shot catalog unavailable ({type(exc).__name__})")

        if catalog_examples:
            benchmark_documents = {
                example.metadata.source_case_id: _catalog_search_text(example)
                for example in catalog_examples
                if example.metadata is not None
            }
            benchmark_scores, few_shot_mode, score_warnings = self._score_documents(
                query,
                benchmark_documents,
            )
            warnings.extend(score_warnings)
            ranked = sorted(
                catalog_examples,
                key=lambda example: (
                    -benchmark_scores[_catalog_source_case_id(example)].combined,
                    _catalog_source_case_id(example),
                ),
            )
            for catalog_example in ranked:
                source_case_id = _catalog_source_case_id(catalog_example)
                score = benchmark_scores[source_case_id]
                if score.combined <= 0:
                    break
                prompt_example = _catalog_prompt_example(catalog_example, score)
                separator_length = 2 if selected_examples else 0
                current_length = sum(len(example.render()) for example in selected_examples)
                current_length += max(0, len(selected_examples) - 1) * 2
                if current_length + separator_length + len(prompt_example.render()) <= self.max_examples_chars:
                    selected_examples.append(prompt_example)
                    break
            else:
                warnings.append("No relevant SOAP few-shot fits the character budget")

        retrieval_mode = _effective_retrieval_mode(template_mode, few_shot_mode)
        metadata = SOAPRetrievalMetadata(
            template_id=str(template.template_id),
            template_version=str(template.version),
            retrieval_mode=retrieval_mode,
            template_retrieval_mode=template_mode,
            few_shot_retrieval_mode=few_shot_mode,
            template_scores=template_scores,
            benchmark_scores=benchmark_scores,
            selected_example_ids=tuple(example.example_id for example in selected_examples),
            selection_reason=selection_reason,
            warnings=tuple(dict.fromkeys(warnings)),
        )
        return SOAPRetrievalResult(
            template=template,
            query=query,
            examples=tuple(selected_examples[:2]),
            metadata=metadata,
        )

    def _select_template(
        self,
        templates: Mapping[str, Any],
        scores: Mapping[str, RetrievalScore],
        context: SOAPRenderContext,
    ) -> tuple[str, str]:
        if context.age_bucket == "pediatric" and PEDIATRIC_TEMPLATE_ID in templates:
            return PEDIATRIC_TEMPLATE_ID, "pediatrics_age_priority"

        specialty_ids = sorted(template_id for template_id in templates if template_id != GENERAL_TEMPLATE_ID)
        if not specialty_ids:
            return GENERAL_TEMPLATE_ID, "general_only_template"

        best_id = max(specialty_ids, key=lambda template_id: (scores[template_id].combined, template_id))
        best_score = scores[best_id].combined
        general_score = scores[GENERAL_TEMPLATE_ID].combined
        if best_score >= self.specialty_threshold and best_score - general_score >= self.specialty_margin:
            return best_id, "specialty_threshold_and_margin"
        return GENERAL_TEMPLATE_ID, "general_threshold_or_margin_fallback"

    def _score_documents(
        self,
        query: str,
        documents: Mapping[str, str],
    ) -> tuple[dict[str, RetrievalScore], RetrievalMode, list[str]]:
        lexical_scores = _lexical_scores(query, documents)
        if not documents:
            return {}, "not_available", []
        if not query.strip():
            return (
                {key: RetrievalScore(lexical=0.0, dense=None, combined=0.0) for key in documents},
                "not_available",
                [],
            )
        if not self.enable_dense:
            return (
                {
                    key: RetrievalScore(lexical=lexical_scores[key], dense=None, combined=lexical_scores[key])
                    for key in documents
                },
                "lexical",
                [],
            )

        if self._dense_failure is not None and time.monotonic() < self._dense_retry_after:
            return (
                {
                    key: RetrievalScore(lexical=lexical_scores[key], dense=None, combined=lexical_scores[key])
                    for key in documents
                },
                "lexical_fallback",
                [self._dense_failure],
            )

        keys = list(documents)
        try:
            with self._dense_cache_lock:
                query_vector = self._dense_query_cache.get(query)
            if query_vector is None:
                query_vectors = list(self.dense_encoder.encode([query]))
                if len(query_vectors) != 1:
                    raise ValueError("dense encoder did not return one query vector")
                query_vector = query_vectors[0]
                with self._dense_cache_lock:
                    self._dense_query_cache[query] = query_vector

            cache_key = tuple((key, documents[key]) for key in keys)
            with self._dense_cache_lock:
                document_vectors = self._dense_document_cache.get(cache_key)
                if document_vectors is None:
                    encoded_documents = tuple(self.dense_encoder.encode([documents[key] for key in keys]))
                    if len(encoded_documents) != len(keys):
                        raise ValueError("dense encoder returned the wrong number of document vectors")
                    document_vectors = encoded_documents
                    self._dense_document_cache[cache_key] = document_vectors

            dense_scores = {
                key: _cosine_similarity(query_vector, document_vectors[index]) for index, key in enumerate(keys)
            }
        except Exception as exc:
            self._dense_failure = f"Dense SOAP retrieval unavailable; using lexical fallback ({type(exc).__name__})"
            self._dense_retry_after = time.monotonic() + self.dense_retry_cooldown_seconds
            return (
                {
                    key: RetrievalScore(lexical=lexical_scores[key], dense=None, combined=lexical_scores[key])
                    for key in documents
                },
                "lexical_fallback",
                [self._dense_failure],
            )

        self._dense_failure = None
        self._dense_retry_after = 0.0
        return (
            {
                key: RetrievalScore(
                    lexical=lexical_scores[key],
                    dense=dense_scores[key],
                    combined=self.dense_weight * dense_scores[key] + self.lexical_weight * lexical_scores[key],
                )
                for key in keys
            },
            "hybrid",
            [],
        )


def build_grounded_retrieval_query(
    facts: Sequence[ClinicalFact],
    context: SOAPRenderContext | None = None,
) -> str:
    """Build a retrieval query without fact ids, evidence quotes, or raw identifiers."""
    context = context or SOAPRenderContext()
    parts: list[str] = []
    seen: set[str] = set()
    for fact in facts:
        if fact.category == "other":
            continue
        part = f"{fact.concept}; {fact.text}"
        normalized = unicodedata.normalize("NFKC", part).strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            parts.append(normalized)
    parts.extend(_safe_context_terms(context))
    return "\n".join(parts)


def _safe_context_terms(context: SOAPRenderContext) -> tuple[str, ...]:
    terms: list[str] = []
    age_terms = {
        "pediatric": "age_bucket pediatric trẻ em dưới 18 tuổi",
        "adult": "age_bucket adult người lớn",
        "older_adult": "age_bucket older_adult cao tuổi",
    }
    if context.age_bucket in age_terms:
        terms.append(age_terms[context.age_bucket])
    gender_terms = {
        "male": "gender male nam",
        "female": "gender female nữ",
        "other": "gender other khác",
    }
    if context.gender in gender_terms:
        terms.append(gender_terms[context.gender])
    encounter_bucket = _encounter_bucket(context.encounter_type)
    if encounter_bucket:
        terms.append(f"encounter_type {encounter_bucket}")
    return tuple(terms)


def _encounter_bucket(value: str | None) -> str | None:
    if not value:
        return None
    normalized = _fold_text(value)
    buckets = (
        (("outpatient", "ngoai tru", "clinic"), "outpatient ngoại trú"),
        (("inpatient", "noi tru", "hospitalized"), "inpatient nội trú"),
        (("emergency", "cap cuu", "er", "ed"), "emergency cấp cứu"),
        (("telehealth", "telemedicine", "tu xa"), "telehealth từ xa"),
        (("preventive", "checkup", "kiem tra dinh ky"), "preventive dự phòng"),
    )
    padded = f" {normalized} "
    for aliases, label in buckets:
        if any(alias == normalized or f" {alias} " in padded for alias in aliases):
            return label
    return "other"


def _template_search_text(template: Any) -> str:
    return "\n".join(
        (
            str(template.template_id).replace("_", " "),
            str(template.display_name),
            str(template.use_when),
        )
    )


def _select_synthetic_example(template: Any) -> RetrievedSOAPExample | None:
    examples = tuple(getattr(template, "few_shot_examples", ()))
    if not examples:
        return None
    example = examples[0]
    output_payload = example.output
    if tuple(output_payload) == SOAP_LONG_SECTION_ORDER:
        output = {
            short: str(output_payload[long]).strip()
            for short, long in zip(SOAP_SHORT_SECTION_ORDER, SOAP_LONG_SECTION_ORDER, strict=True)
        }
    elif tuple(output_payload) == SOAP_SHORT_SECTION_ORDER:
        output = {code: str(output_payload[code]).strip() for code in SOAP_SHORT_SECTION_ORDER}
    else:
        raise SOAPRetrievalError(
            f"Synthetic example {example.example_id} must contain the four canonical SOAP sections"
        )
    return RetrievedSOAPExample(
        example_id=f"synthetic:{example.example_id}",
        source="synthetic",
        input_text=str(example.input).strip(),
        output=output,
    )


def _catalog_source_case_id(example: FewShotExample) -> str:
    if example.metadata is None:
        raise SOAPRetrievalError(f"Catalog example {example.example_id} is missing provenance metadata")
    return example.metadata.source_case_id


def _catalog_search_text(example: FewShotExample) -> str:
    return "\n".join((example.input, *example.output.values()))


def _catalog_prompt_example(
    example: FewShotExample,
    score: RetrievalScore,
) -> RetrievedSOAPExample:
    output = {
        short: example.output[long]
        for short, long in zip(SOAP_SHORT_SECTION_ORDER, SOAP_LONG_SECTION_ORDER, strict=True)
    }
    return RetrievedSOAPExample(
        example_id=f"aci:{_catalog_source_case_id(example)}",
        source="aci_benchmark",
        input_text=example.input,
        output=output,
        score=score,
    )


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(unicodedata.normalize("NFKC", text).casefold())


def _fold_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text).casefold()
    without_marks = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(_TOKEN_RE.findall(without_marks))


def _lexical_scores(query: str, documents: Mapping[str, str]) -> dict[str, float]:
    """Return absolute TF-IDF cosine scores in the [0, 1] range."""
    if not documents:
        return {}
    query_counter = Counter(_tokenize(query))
    document_counters = {key: Counter(_tokenize(text)) for key, text in documents.items()}
    if not query_counter:
        return {key: 0.0 for key in documents}

    document_frequency: Counter[str] = Counter()
    for counter in document_counters.values():
        document_frequency.update(counter.keys())
    corpus_size = len(document_counters)

    def idf(token: str) -> float:
        return math.log((corpus_size + 1) / (document_frequency[token] + 1)) + 1.0

    def vector(counter: Counter[str]) -> dict[str, float]:
        return {token: (1.0 + math.log(count)) * idf(token) for token, count in counter.items()}

    query_vector = vector(query_counter)
    return {key: _sparse_cosine(query_vector, vector(counter)) for key, counter in document_counters.items()}


def _sparse_cosine(left: Mapping[str, float], right: Mapping[str, float]) -> float:
    dot = sum(value * right.get(token, 0.0) for token, value in left.items())
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (left_norm * right_norm)))


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or len(left) == 0:
        raise ValueError("dense vectors must be non-empty and have equal dimensions")
    left_values = [float(value) for value in left]
    right_values = [float(value) for value in right]
    if any(not math.isfinite(value) for value in (*left_values, *right_values)):
        raise ValueError("dense vectors must contain only finite values")
    dot = sum(a * b for a, b in zip(left_values, right_values, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left_values))
    right_norm = math.sqrt(sum(value * value for value in right_values))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (left_norm * right_norm)))


def _effective_retrieval_mode(
    template_mode: RetrievalMode,
    few_shot_mode: RetrievalMode,
) -> RetrievalMode:
    modes = {template_mode, few_shot_mode}
    if "lexical_fallback" in modes:
        return "lexical_fallback"
    if "hybrid" in modes:
        return "hybrid"
    if "lexical" in modes:
        return "lexical"
    return "not_available"


__all__ = [
    "DEFAULT_FEW_SHOT_DIRECTORY",
    "DEFAULT_DENSE_MODEL",
    "DEFAULT_DENSE_MODEL_ID",
    "DEFAULT_OPENROUTER_BASE_URL",
    "DenseEncoder",
    "DynamicSOAPRetriever",
    "GENERAL_TEMPLATE_ID",
    "PEDIATRIC_TEMPLATE_ID",
    "OpenRouterBGEEncoder",
    "RetrievedSOAPExample",
    "RetrievalScore",
    "SOAPRetrievalError",
    "SOAPRetrievalMetadata",
    "SOAPRetrievalResult",
    "build_grounded_retrieval_query",
]
