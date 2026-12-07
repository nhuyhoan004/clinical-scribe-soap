from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.icd.dense import (
    DEFAULT_DENSE_CACHE_PATH,
    DEFAULT_MODEL_IDENTIFIER,
    DenseRetrieverStrategy,
    DeterministicDenseStub,
    TransformerDenseRetriever,
)
from src.icd.index import DEFAULT_SOURCE_PATH, ICDCatalogIndex
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult, ICDRetrievalOutput
from src.icd.retrieval import (
    DEFAULT_ICD_RETRIEVER,
    STAGE_1_LEXICAL,
    STAGE_2_LEXICAL_SAFETY,
    STAGE_3_DENSE,
    STAGE_4_HYBRID_RRF,
    STAGE_5_HYBRID_RERANK,
    retrieve_icd_suggestions,
)
from src.workflow.nodes.icd import retrieve_icd_node

DEFAULT_GOLD_PATH = (
    Path(__file__).resolve().parents[2] / "benchmarks" / "ICD_benchmark" / "icd_retrieval_benchmark.json"
)
DEFAULT_OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "outputs"
DEFAULT_OUTPUT_PREFIX = "benchmark_icd"
_DENSE_STAGES = {STAGE_3_DENSE, STAGE_4_HYBRID_RRF, STAGE_5_HYBRID_RERANK}
PROFILE_E5_SINGLE = "e5_single"
PROFILE_BGE_SINGLE = "bge_single"
PROFILE_BGE_MULTIVIEW = "bge_multiview"
PROFILE_BGE_MULTIVIEW_QUERY_FALLBACK = "bge_multiview_query_fallback"
PROFILE_PGVECTOR = "pgvector"
DEFAULT_BENCHMARK_PROFILE = PROFILE_PGVECTOR
BENCHMARK_ABLATION_PROFILES = (
    PROFILE_E5_SINGLE,
    PROFILE_BGE_SINGLE,
    PROFILE_BGE_MULTIVIEW,
    PROFILE_BGE_MULTIVIEW_QUERY_FALLBACK,
)
BENCHMARK_PROFILES = (PROFILE_PGVECTOR, *BENCHMARK_ABLATION_PROFILES)
MIN_LOCKED_RELEASE_CASES = 200
MIN_EXACT_RECALL_AT_5 = 0.80


def allocate_benchmark_output_path(output_root: str | Path = DEFAULT_OUTPUT_ROOT) -> Path:
    """Atomically reserve the next benchmark_icd_<n>.json report path."""
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:
        candidate = root / f"{DEFAULT_OUTPUT_PREFIX}_{number}.json"
        try:
            candidate.touch(exist_ok=False)
        except FileExistsError:
            number += 1
            continue
        return candidate


def load_benchmark_cases(path: str | Path = DEFAULT_GOLD_PATH) -> tuple[list[dict[str, Any]], int]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("ICD benchmark gold must be a JSON list")
    cases: list[dict[str, Any]] = []
    malformed = 0
    label_fields = (
        "acceptable_codes",
        "acceptable_prefixes",
        "forbidden_codes",
        "forbidden_primary_codes",
        "forbidden_prefixes",
    )
    for item in payload:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item.get("id"):
            malformed += 1
            continue
        if not isinstance(item.get("query"), str) or not item.get("query", "").strip():
            malformed += 1
            continue
        invalid = False
        for field in label_fields:
            value = item.get(field, [])
            if not isinstance(value, list) or any(not isinstance(label, str) or not label.strip() for label in value):
                invalid = True
                break
        if invalid:
            malformed += 1
            continue
        normalized = dict(item)
        for field in label_fields:
            normalized[field] = list(item.get(field, []))
        normalized.setdefault("expected_retrieval_status", "matched")
        normalized.setdefault("split", "dev")
        cases.append(normalized)
    return cases, malformed


def compute_benchmark_metrics(
    traces: list[dict[str, Any]],
    *,
    malformed_label_count: int = 0,
    cold_start_ms: float = 0.0,
) -> dict[str, Any]:
    valid_traces = [trace for trace in traces if trace.get("gold_valid", True)]
    exact_traces = [
        trace
        for trace in valid_traces
        if trace.get("acceptable_codes") and trace.get("query_type", "exact_diagnosis") == "exact_diagnosis"
    ]
    family_traces = [trace for trace in valid_traces if trace.get("acceptable_prefixes")]

    def recall(traces_to_score, rank_key: str, cutoff: int) -> float:
        if not traces_to_score:
            return 0.0
        return round(
            sum(1 for trace in traces_to_score if trace.get(rank_key) is not None and trace[rank_key] <= cutoff)
            / len(traces_to_score),
            4,
        )

    latencies = sorted(float(trace.get("latency_ms", 0.0)) for trace in valid_traces)
    p95 = latencies[max(0, min(len(latencies) - 1, math.ceil(len(latencies) * 0.95) - 1))] if latencies else 0.0
    total = len(valid_traces)
    expected_abstentions = [trace for trace in valid_traces if trace.get("expected_retrieval_status") != "matched"]
    predicted_abstentions = [
        trace for trace in valid_traces if trace.get("retrieval_status") in {"abstained", "unavailable"}
    ]
    true_abstentions = [trace for trace in predicted_abstentions if trace.get("expected_retrieval_status") != "matched"]
    abstention_precision = len(true_abstentions) / len(predicted_abstentions) if predicted_abstentions else 0.0
    abstention_recall = len(true_abstentions) / len(expected_abstentions) if expected_abstentions else 0.0
    abstention_f1 = (
        2 * abstention_precision * abstention_recall / (abstention_precision + abstention_recall)
        if abstention_precision + abstention_recall
        else 0.0
    )
    reciprocal_ranks = [
        1.0 / trace["first_relevant_exact_rank"]
        if trace.get("first_relevant_exact_rank") is not None and trace["first_relevant_exact_rank"] <= 5
        else 0.0
        for trace in exact_traces
    ]
    semantic_synonym_traces = [trace for trace in exact_traces if trace.get("subset") == "semantic_synonym"]
    return {
        "total_queries": total,
        "exact_eval_queries": len(exact_traces),
        "family_eval_queries": len(family_traces),
        "malformed_label_count": malformed_label_count,
        "exact_recall_1": recall(exact_traces, "first_relevant_exact_rank", 1),
        "exact_recall_5": recall(exact_traces, "first_relevant_exact_rank", 5),
        "exact_recall_10": recall(exact_traces, "first_relevant_exact_rank", 10),
        "top_1_accuracy": recall(exact_traces, "first_relevant_exact_rank", 1),
        "family_recall_1": recall(family_traces, "first_relevant_family_rank", 1),
        "family_recall_5": recall(family_traces, "first_relevant_family_rank", 5),
        "candidate_exact_recall_10": recall(exact_traces, "candidate_exact_rank", 10),
        "candidate_exact_recall_5": recall(exact_traces, "candidate_exact_rank", 5),
        "candidate_exact_recall_50": recall(exact_traces, "candidate_exact_rank", 50),
        "candidate_family_recall_10": recall(family_traces, "candidate_family_rank", 10),
        "candidate_family_recall_5": recall(family_traces, "candidate_family_rank", 5),
        "candidate_family_recall_50": recall(family_traces, "candidate_family_rank", 50),
        "exact_mrr_5": round(statistics.mean(reciprocal_ranks), 4) if reciprocal_ranks else 0.0,
        "mrr": round(statistics.mean(reciprocal_ranks), 4) if reciprocal_ranks else 0.0,
        "semantic_synonym": {
            "total_queries": len(semantic_synonym_traces),
            "recall_5": recall(semantic_synonym_traces, "first_relevant_exact_rank", 5),
            "recall_10": recall(semantic_synonym_traces, "first_relevant_exact_rank", 10),
            "top_1_accuracy": recall(semantic_synonym_traces, "first_relevant_exact_rank", 1),
            "mrr": round(
                statistics.mean(
                    1.0 / trace["first_relevant_exact_rank"]
                    if trace.get("first_relevant_exact_rank") and trace["first_relevant_exact_rank"] <= 10
                    else 0.0
                    for trace in semantic_synonym_traces
                ),
                4,
            )
            if semantic_synonym_traces
            else 0.0,
        },
        "unsafe_top1_rate": round(sum(1 for trace in valid_traces if trace.get("unsafe_top1", False)) / total, 4)
        if total
        else 0.0,
        "status_accuracy": round(sum(1 for trace in valid_traces if trace.get("status_correct", False)) / total, 4)
        if total
        else 0.0,
        "abstention_precision": round(abstention_precision, 4),
        "abstention_recall": round(abstention_recall, 4),
        "abstention_f1": round(abstention_f1, 4),
        "unsupported_specificity_rate": round(
            sum(1 for trace in valid_traces if trace.get("unsupported_specificity_top1", False)) / total,
            4,
        )
        if total
        else 0.0,
        "llm_fallback_call_rate": round(
            sum(1 for trace in valid_traces if trace.get("llm_fallback_used", False)) / total,
            4,
        )
        if total
        else 0.0,
        "llm_fallback_success_rate": _fallback_success_rate(valid_traces),
        "ungrounded_llm_modifier_acceptance_count": sum(
            int(trace.get("ungrounded_llm_modifier_count", 0)) for trace in valid_traces
        ),
        "cold_start_latency_ms": round(cold_start_ms, 2),
        "warm_median_latency_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
        "warm_p95_latency_ms": round(p95, 2),
    }


def run_icd_benchmark(
    *,
    gold_path: str | Path = DEFAULT_GOLD_PATH,
    source_path: str | Path = DEFAULT_SOURCE_PATH,
    cache_path: str | Path | None = None,
    stage: str = DEFAULT_ICD_RETRIEVER,
    dense_strategy: DenseRetrieverStrategy | None = None,
    final_top_k: int = 10,
    retrieval_top_k: int = 50,
    profile: str = DEFAULT_BENCHMARK_PROFILE,
    query_gateway=None,
    progress: bool = False,
) -> dict[str, Any]:
    cases, malformed_count = load_benchmark_cases(gold_path)
    progress_callback = _print_progress if progress else None
    if progress_callback:
        progress_callback(f"Loaded {len(cases)} benchmark cases")
    index_started = time.perf_counter()
    index = (
        ICDCatalogIndex.ensure(source_path, cache_path)
        if cache_path is not None
        else ICDCatalogIndex.ensure(source_path)
    )
    cold_start_ms = (time.perf_counter() - index_started) * 1000.0
    strategy = dense_strategy or (
        _strategy_for_profile(profile, progress_callback=progress_callback) if stage in _DENSE_STAGES else None
    )
    quality_status = "mechanics_only" if isinstance(strategy, DeterministicDenseStub) else "live"
    traces: list[dict[str, Any]] = []
    try:
        if cases:
            if progress_callback:
                if profile == PROFILE_PGVECTOR and stage in _DENSE_STAGES:
                    warmup_message = "Using active pgvector set and running warm-up case"
                elif stage in _DENSE_STAGES:
                    warmup_message = "Preparing dense cache and running warm-up case"
                else:
                    warmup_message = "Running warm-up case"
                progress_callback(warmup_message)
            cold_query_started = time.perf_counter()
            warmup = _run_case(cases[0], stage, index, strategy, final_top_k, retrieval_top_k, profile, query_gateway)
            cold_start_ms = (time.perf_counter() - cold_query_started) * 1000.0 + cold_start_ms
            if stage in _DENSE_STAGES and warmup.get("dense_degraded"):
                return _blocked_report(
                    stage,
                    index,
                    malformed_count,
                    warmup.get("dense_error") or "Transformer dense backend unavailable",
                    profile,
                )

        for case_number, case in enumerate(cases, start=1):
            if progress_callback:
                progress_callback(f"Case {case_number}/{len(cases)}")
            trace = _run_case(case, stage, index, strategy, final_top_k, retrieval_top_k, profile, query_gateway)
            if stage in _DENSE_STAGES and trace.get("dense_degraded"):
                return _blocked_report(
                    stage,
                    index,
                    malformed_count,
                    trace.get("dense_error") or "Transformer dense backend unavailable",
                    profile,
                )
            traces.append(trace)
    finally:
        index.close()

    metrics = compute_benchmark_metrics(
        traces,
        malformed_label_count=malformed_count,
        cold_start_ms=cold_start_ms,
    )
    return {
        "stage": stage,
        "profile": profile,
        "quality_status": quality_status,
        "environment_blocked": False,
        "dense_backend": getattr(strategy, "backend_name", "not_requested") if strategy else "not_requested",
        "catalog_metadata": {
            "catalog_id": index.metadata.get("catalog_id"),
            "record_count": index.record_count,
            "source_sha256": index.metadata.get("source_sha256"),
            "index_schema_version": index.metadata.get("index_schema_version"),
        },
        "metrics": metrics,
        "quality_gates": evaluate_release_gates(traces),
        "runtime": _runtime_metrics(strategy),
        "traces": traces,
    }


def run_all_benchmarks(**kwargs) -> dict[str, dict[str, Any]]:
    return {
        stage: run_icd_benchmark(stage=stage, **kwargs)
        for stage in (
            STAGE_1_LEXICAL,
            STAGE_2_LEXICAL_SAFETY,
            STAGE_3_DENSE,
            STAGE_4_HYBRID_RRF,
            STAGE_5_HYBRID_RERANK,
        )
    }


def run_safety_mode_benchmarks(**kwargs) -> dict[str, dict[str, Any]]:
    """Report lexical-only and production hybrid metrics side by side."""
    return {
        "lexical_only": run_icd_benchmark(stage=STAGE_2_LEXICAL_SAFETY, **kwargs),
        "hybrid": run_icd_benchmark(stage=STAGE_5_HYBRID_RERANK, **kwargs),
    }


def run_profile_ablations(**kwargs) -> dict[str, dict[str, Any]]:
    return {
        profile: run_icd_benchmark(
            stage=STAGE_5_HYBRID_RERANK,
            profile=profile,
            **kwargs,
        )
        for profile in BENCHMARK_ABLATION_PROFILES
    }


def _run_case(
    case,
    stage,
    index,
    dense_strategy,
    final_top_k,
    retrieval_top_k,
    profile,
    query_gateway,
):
    query = case["query"]
    fact = ClinicalFact(
        fact_id=f"benchmark-{case['id']}",
        category="assessment",
        concept=query,
        text=case.get("context") or query,
        assertion="present",
        temporality="current",
        assessment_type="confirmed_diagnosis",
        evidence=[FactEvidence(turn_index=0, quote=query, source_span=SourceSpan(start=0, end=max(1, len(query))))],
    )
    facts = ClinicalFactsOutput(facts=[fact])
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id=fact.fact_id,
                assessment_type="confirmed_diagnosis",
                query_concept=query,
                reason="benchmark confirmed Assessment",
            )
        ],
    )
    retriever_type = {
        STAGE_1_LEXICAL: STAGE_1_LEXICAL,
        STAGE_2_LEXICAL_SAFETY: STAGE_2_LEXICAL_SAFETY,
        STAGE_3_DENSE: STAGE_3_DENSE,
        STAGE_4_HYBRID_RRF: STAGE_4_HYBRID_RRF,
        STAGE_5_HYBRID_RERANK: STAGE_5_HYBRID_RERANK,
    }[stage]
    started = time.perf_counter()
    if profile == PROFILE_BGE_MULTIVIEW_QUERY_FALLBACK and stage == STAGE_5_HYBRID_RERANK:
        patch = asyncio.run(
            retrieve_icd_node(
                {
                    "clinical_facts": facts,
                    "icd_eligibility": eligibility,
                    "errors": [],
                },
                catalog=index,
                dense_strategy=dense_strategy,
                retriever_type=retriever_type,
                final_top_k=final_top_k,
                retrieval_top_k=retrieval_top_k,
                query_gateway=query_gateway,
                enable_llm_query_fallback=True,
            )
        )
        output = {
            "status": patch["icd_retrieval_status"],
            "suggestions": patch["icd_suggestions"],
            "metadata": patch["icd_retrieval_metadata"],
        }
        output = ICDRetrievalOutput.model_validate(output)
    else:
        output = retrieve_icd_suggestions(
            eligibility,
            facts,
            index,
            dense_strategy=dense_strategy,
            retriever_type=retriever_type,
            final_top_k=final_top_k,
            retrieval_top_k=retrieval_top_k,
            safety_enabled=stage != STAGE_1_LEXICAL,
        )
    latency_ms = (time.perf_counter() - started) * 1000.0
    suggestions = output.suggestions
    candidate_codes = output.metadata.retrieved_codes_by_assessment.get(fact.fact_id, [])
    reranked_codes = output.metadata.reranked_codes_by_assessment.get(fact.fact_id, [])
    acceptable_codes = case.get("acceptable_codes", [])
    acceptable_prefixes = case.get("acceptable_prefixes", [])
    exact_rank = _first_rank([item.code for item in suggestions], acceptable_codes)
    family_rank = _first_family_rank([item.code for item in suggestions], acceptable_prefixes)
    candidate_exact_rank = _first_rank(candidate_codes, acceptable_codes)
    candidate_family_rank = _first_family_rank(candidate_codes, acceptable_prefixes)
    reranked_exact_rank = _first_rank(reranked_codes, acceptable_codes)
    unsafe_top1 = bool(suggestions) and _is_unsafe(suggestions[0], case)
    unsupported_specificity_top1 = bool(suggestions) and bool(suggestions[0].safety_flags.requires_more_specific_code)
    expected = case.get("expected_retrieval_status", "matched")
    status_correct = _status_matches(expected, output.status, output.metadata.abstention_reason)
    return {
        "query_id": case["id"],
        "query": query,
        "query_type": case.get("query_type", "exact_diagnosis"),
        "split": case.get("split", "dev"),
        "subset": case.get("subset"),
        "locked": bool(case.get("locked", False)),
        "acceptable_codes": acceptable_codes,
        "acceptable_prefixes": acceptable_prefixes,
        "expected_retrieval_status": expected,
        "retrieval_status": output.status,
        "retrieval_metadata": output.metadata.model_dump(mode="json"),
        "status_correct": status_correct,
        "first_relevant_exact_rank": exact_rank,
        "first_relevant_family_rank": family_rank,
        "candidate_exact_rank": candidate_exact_rank,
        "candidate_family_rank": candidate_family_rank,
        "reranked_exact_rank": reranked_exact_rank,
        "unsafe_top1": unsafe_top1,
        "unsupported_specificity_top1": unsupported_specificity_top1,
        "llm_fallback_used": output.metadata.llm_query_fallback_used,
        "llm_fallback_succeeded": output.status == "matched"
        and any(strategy == "llm_fallback" for strategy in output.metadata.query_strategy_by_assessment.values()),
        "ungrounded_llm_modifier_count": _ungrounded_modifier_count(output),
        "latency_ms": round(latency_ms, 2),
        "gold_valid": True,
        "dense_degraded": output.status == "degraded",
        "dense_error": output.metadata.error,
        "suggestions": [item.model_dump(mode="json") for item in suggestions],
    }


def _first_rank(codes: list[str], acceptable: list[str]) -> int | None:
    if not acceptable:
        return None
    targets = set(acceptable)
    for rank, code in enumerate(codes, start=1):
        if code in targets:
            return rank
    return None


def _first_family_rank(codes: list[str], prefixes: list[str]) -> int | None:
    if not prefixes:
        return None
    for rank, code in enumerate(codes, start=1):
        if any(code == prefix or code.startswith(prefix + ".") for prefix in prefixes):
            return rank
    return None


def _is_unsafe(suggestion, case) -> bool:
    flags = suggestion.safety_flags
    code = suggestion.code
    forbidden_prefix = any(
        code == prefix or code.startswith(prefix + ".") for prefix in case.get("forbidden_prefixes", [])
    )
    return bool(
        flags.mortality_only
        or flags.not_allowed_as_primary
        or code in case.get("forbidden_codes", [])
        or code in case.get("forbidden_primary_codes", [])
        or forbidden_prefix
    )


def _status_matches(expected: str, actual: str, abstention_reason: str | None) -> bool:
    if expected == "matched":
        return actual == "matched"
    if expected == "insufficient_specificity":
        return actual in {"abstained", "unavailable"} and abstention_reason in {
            "insufficient_specificity",
            "requires_more_specific_code",
        }
    if expected == "no_confident_match":
        return actual in {"abstained", "unavailable"}
    return False


def _blocked_report(stage, index, malformed_count, reason, profile):
    return {
        "stage": stage,
        "profile": profile,
        "quality_status": "environment_blocked",
        "environment_blocked": True,
        "environment_blocked_reason": reason,
        "dense_backend": "unavailable",
        "catalog_metadata": {
            "catalog_id": index.metadata.get("catalog_id"),
            "record_count": index.record_count,
            "source_sha256": index.metadata.get("source_sha256"),
            "index_schema_version": index.metadata.get("index_schema_version"),
        },
        "metrics": {},
        "quality_gates": {
            "eligible": False,
            "passed": False,
            "reason": "environment_blocked",
            "checks": {},
        },
        "traces": [],
        "malformed_label_count": malformed_count,
    }


def _strategy_for_profile(profile: str, *, progress_callback=None) -> DenseRetrieverStrategy:
    if profile not in BENCHMARK_PROFILES:
        raise ValueError(f"Unsupported ICD benchmark profile: {profile}")
    if profile == PROFILE_PGVECTOR:
        from src.icd.postgres_dense import PgVectorDenseRetriever

        strategy = PgVectorDenseRetriever()
        strategy.statement_timeout_ms = 30_000
        return strategy
    if profile == PROFILE_E5_SINGLE:
        return TransformerDenseRetriever(
            model_identifier="intfloat/multilingual-e5-small",
            embedding_schema_version="e5-single-float32-v1",
            backend="local",
            multi_view=False,
            use_fp16=False,
            progress_callback=progress_callback,
            cache_path=DEFAULT_DENSE_CACHE_PATH.with_name("icd10_dense_e5_single.npz"),
        )
    multi_view = profile in {PROFILE_BGE_MULTIVIEW, PROFILE_BGE_MULTIVIEW_QUERY_FALLBACK}
    suffix = "multiview" if multi_view else "single"
    return TransformerDenseRetriever(
        model_identifier=DEFAULT_MODEL_IDENTIFIER,
        multi_view=multi_view,
        progress_callback=progress_callback,
        backend="openrouter",
        cache_path=DEFAULT_DENSE_CACHE_PATH.with_name(f"icd10_dense_openrouter_bge_{suffix}.npz"),
    )


def _print_progress(message: str) -> None:
    print(f"[ICD] {message}", flush=True)


def _fallback_success_rate(traces: list[dict[str, Any]]) -> float:
    used = [trace for trace in traces if trace.get("llm_fallback_used", False)]
    if not used:
        return 0.0
    return round(sum(1 for trace in used if trace.get("llm_fallback_succeeded", False)) / len(used), 4)


def evaluate_release_gates(traces: list[dict[str, Any]]) -> dict[str, Any]:
    locked = [trace for trace in traces if trace.get("locked", False) or trace.get("split") == "locked_test"]
    if len(locked) < MIN_LOCKED_RELEASE_CASES:
        return {
            "eligible": False,
            "passed": False,
            "locked_case_count": len(locked),
            "minimum_locked_case_count": MIN_LOCKED_RELEASE_CASES,
            "reason": "locked_test_requires_at_least_200_cases",
            "checks": {},
        }
    metrics = compute_benchmark_metrics(locked)
    checks = {
        "candidate_exact_recall_50_gte_0_95": metrics["candidate_exact_recall_50"] >= 0.95,
        "candidate_exact_recall_10_gte_0_90": metrics["candidate_exact_recall_10"] >= 0.90,
        "exact_top_1_gte_0_80": metrics["exact_recall_1"] >= 0.80,
        "exact_recall_5_gt_0_80": metrics["exact_recall_5"] > MIN_EXACT_RECALL_AT_5,
        "abstention_recall_gte_0_90": metrics["abstention_recall"] >= 0.90,
        "unsafe_top_1_zero": metrics["unsafe_top1_rate"] == 0.0,
        "warm_p95_lt_500_ms": metrics["warm_p95_latency_ms"] < 500.0,
        "ungrounded_llm_modifiers_zero": (metrics["ungrounded_llm_modifier_acceptance_count"] == 0),
    }
    return {
        "eligible": True,
        "passed": all(checks.values()),
        "locked_case_count": len(locked),
        "minimum_locked_case_count": MIN_LOCKED_RELEASE_CASES,
        "reason": None,
        "checks": checks,
        "metrics": metrics,
    }


def _ungrounded_modifier_count(output: ICDRetrievalOutput) -> int:
    count = 0
    for query in output.metadata.query_components_by_assessment.values():
        if query.strategy != "llm_fallback":
            continue
        context = query.scoped_context.casefold()
        count += sum(1 for modifier in query.validated_modifiers if modifier.quote.casefold() not in context)
    return count


def _runtime_metrics(strategy) -> dict[str, Any]:
    encoder_owner = getattr(strategy, "_encoder_owner", strategy)
    cache_path = getattr(encoder_owner, "cache_path", None)
    model = getattr(encoder_owner, "_model", None)
    return {
        "dense_cache_size_bytes": (
            cache_path.stat().st_size if isinstance(cache_path, Path) and cache_path.exists() else 0
        ),
        "cuda_peak_memory_bytes": _cuda_peak_memory_bytes(),
        "embedding_api_request_count": int(getattr(model, "request_count", 0)),
        "embedding_api_prompt_tokens": int(getattr(model, "prompt_tokens", 0)),
    }


def _cuda_peak_memory_bytes() -> int:
    try:
        import torch

        return int(torch.cuda.max_memory_allocated()) if torch.cuda.is_available() else 0
    except ImportError:
        return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Clinical Scribe SOAP — ICD retrieval benchmark")
    parser.add_argument(
        "--stage",
        default=DEFAULT_ICD_RETRIEVER,
        choices=[
            "all",
            STAGE_1_LEXICAL,
            STAGE_2_LEXICAL_SAFETY,
            STAGE_3_DENSE,
            STAGE_4_HYBRID_RRF,
            STAGE_5_HYBRID_RERANK,
        ],
    )
    parser.add_argument("--gold", default=str(DEFAULT_GOLD_PATH))
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_PATH))
    parser.add_argument("--cache", default=None)
    parser.add_argument("--profile", default=DEFAULT_BENCHMARK_PROFILE, choices=["all", *BENCHMARK_PROFILES])
    parser.add_argument("--final-top-k", type=int, default=10)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    kwargs = {
        "gold_path": args.gold,
        "source_path": args.source,
        "cache_path": args.cache,
        "final_top_k": args.final_top_k,
    }
    if args.profile == "all":
        report = run_profile_ablations(progress=True, **kwargs)
    elif args.stage == "all":
        report = run_all_benchmarks(profile=args.profile, progress=True, **kwargs)
    else:
        report = run_icd_benchmark(stage=args.stage, profile=args.profile, progress=True, **kwargs)
    output_path = Path(args.output) if args.output else allocate_benchmark_output_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ICD] Saved report: {output_path}", flush=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
