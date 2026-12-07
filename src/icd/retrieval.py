from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from src.extraction.models import ClinicalFact, ClinicalFactsOutput
from src.icd.dense import (
    DenseBackendUnavailable,
    DenseRetrieverStrategy,
    get_default_dense_retriever,
)
from src.icd.index import ICDCatalogIndex
from src.icd.lexical import LexicalRetriever
from src.icd.models import (
    ICDEligibilityOutput,
    ICDRetrievalMetadata,
    ICDRetrievalOutput,
    ICDRetrievalQuery,
    ICDSafetyFlags,
    ICDSuggestion,
    RetrievalHit,
)
from src.icd.postgres_dense import normalize_exact_term
from src.icd.query import prepare_concept_only_query
from src.icd.rerank import confidence_abstention_reason, rerank_hits
from src.icd.safety import apply_catalog_safety
from src.icd.text import canonicalize_query

LEXICAL_SAFETY_FALLBACK = "lexical_safety_fallback"
LEXICAL_RERANK_SAFETY_FALLBACK = "lexical_rerank_safety_fallback"
STAGE_1_LEXICAL = "stage_1_lexical"
STAGE_2_LEXICAL_SAFETY = "stage_2_lexical_safety"
STAGE_3_DENSE = "stage_3_dense"
STAGE_4_HYBRID_RRF = "stage_4_hybrid_rrf"
STAGE_5_HYBRID_RERANK = "stage_5_hybrid_rerank"
DEFAULT_ICD_RETRIEVER = STAGE_5_HYBRID_RERANK

_DENSE_RETRIEVERS = {STAGE_3_DENSE, STAGE_4_HYBRID_RRF, STAGE_5_HYBRID_RERANK}


def fuse_ranked_hits(
    lexical_hits: Sequence[RetrievalHit],
    dense_hits: Sequence[RetrievalHit],
    *,
    rrf_k: int = 60,
    top_k: int = 50,
) -> list[RetrievalHit]:
    if rrf_k < 1 or top_k < 1:
        return []
    merged: dict[str, dict[str, object]] = {}
    _add_rrf_branch(merged, lexical_hits, "lexical", rrf_k)
    _add_rrf_branch(merged, dense_hits, "dense", rrf_k)
    ordered = sorted(
        merged.values(),
        key=lambda item: (-float(item["score"]), str(item["record"].code), str(item["record"].record_id)),
    )[:top_k]
    return [
        RetrievalHit(
            record=item["record"],
            retrieval_score=float(item["score"]),
            score_kind="rrf",
            matched_step="rrf",
            lexical_rank=item.get("lexical_rank"),
            dense_rank=item.get("dense_rank"),
            dense_score=item.get("dense_score"),
            fused_rrf_score=float(item["score"]),
        )
        for item in ordered
    ]


def retrieve_icd_suggestions(
    eligibility: ICDEligibilityOutput,
    facts: ClinicalFactsOutput | Sequence[ClinicalFact],
    index: ICDCatalogIndex,
    dense_strategy: DenseRetrieverStrategy | None = None,
    retriever_type: str = DEFAULT_ICD_RETRIEVER,
    final_top_k: int = 10,
    retrieval_top_k: int = 50,
    rrf_k: int = 60,
    safety_enabled: bool = True,
    prepared_queries: Mapping[str, ICDRetrievalQuery] | None = None,
) -> ICDRetrievalOutput:
    if final_top_k < 1 or retrieval_top_k < 1:
        raise ValueError("final_top_k and retrieval_top_k must be positive")
    fact_items = facts.facts if isinstance(facts, ClinicalFactsOutput) else list(facts)
    fact_by_id = {fact.fact_id: fact for fact in fact_items}
    eligible = [item for item in eligibility.assessments if item.status == "eligible"]
    metadata = ICDRetrievalMetadata(
        requested_retriever=retriever_type,
        effective_retriever=retriever_type,
        dense_backend=("not_requested" if retriever_type not in _DENSE_RETRIEVERS else "unavailable"),
        catalog_record_count=index.record_count,
    )
    if not eligible:
        metadata.effective_retriever = "not_run"
        metadata.dense_backend = "not_run"
        return ICDRetrievalOutput(status="not_run", suggestions=[], metadata=metadata)
    if retriever_type not in {
        STAGE_1_LEXICAL,
        STAGE_2_LEXICAL_SAFETY,
        STAGE_3_DENSE,
        STAGE_4_HYBRID_RRF,
        STAGE_5_HYBRID_RERANK,
    }:
        raise ValueError(f"Unsupported ICD retriever: {retriever_type}")

    lexical = LexicalRetriever(index)
    strategy = dense_strategy or get_default_dense_retriever()
    metadata.dense_model_identifier = getattr(strategy, "model_identifier", None)
    metadata.dense_view_schema_version = getattr(strategy, "view_schema_version", None)
    effective = retriever_type
    dense_backend = (
        "not_requested"
        if retriever_type in {STAGE_1_LEXICAL, STAGE_2_LEXICAL_SAFETY}
        else getattr(strategy, "backend_name", "unknown")
    )
    degraded = False
    all_suggestions: list[ICDSuggestion] = []
    abstention_reasons: list[str] = []
    candidate_top_k = max(retrieval_top_k, final_top_k + 1)

    for assessment in eligible:
        fact = fact_by_id.get(assessment.assessment_fact_id)
        if (
            fact is None
            or fact.category != "assessment"
            or fact.assessment_type
            not in {
                "confirmed_diagnosis",
                "working_diagnosis",
                "undifferentiated",
            }
        ):
            raise ValueError(f"Eligible Assessment fact not found or invalid: {assessment.assessment_fact_id}")
        raw_query = fact.concept
        prepared = prepared_queries.get(assessment.assessment_fact_id) if prepared_queries else None
        if prepared is not None and prepared.assessment_fact_id != assessment.assessment_fact_id:
            raise ValueError("Prepared ICD query assessment_fact_id mismatch")
        if retriever_type == STAGE_5_HYBRID_RERANK:
            prepared = prepared or prepare_concept_only_query(fact)
            lexical_query = prepared.lexical_text
            dense_query = prepared.dense_text
            rerank_query = prepared.rerank_text
            metadata.query_strategy_by_assessment[assessment.assessment_fact_id] = prepared.strategy
            metadata.query_components_by_assessment[assessment.assessment_fact_id] = prepared
        else:
            lexical_query = raw_query
            dense_query = raw_query
            rerank_query = raw_query
        query = canonicalize_query(lexical_query) if retriever_type == STAGE_5_HYBRID_RERANK else lexical_query
        metadata.normalized_queries[assessment.assessment_fact_id] = query
        lexical_hits = lexical.retrieve(query, top_k=candidate_top_k)
        suggestion_mode = "hybrid"
        if retriever_type in {STAGE_1_LEXICAL, STAGE_2_LEXICAL_SAFETY} or degraded:
            if degraded:
                ranked_hits, suggestion_mode = _degraded_hits(index, raw_query, lexical_hits)
            else:
                ranked_hits = _lexical_hits(lexical_hits)
                suggestion_mode = "lexical_only"
        else:
            try:
                dense_hits = strategy.retrieve(index, dense_query, top_k=candidate_top_k)
            except DenseBackendUnavailable as exc:
                degraded = True
                effective = (
                    LEXICAL_RERANK_SAFETY_FALLBACK
                    if retriever_type == STAGE_5_HYBRID_RERANK
                    else LEXICAL_SAFETY_FALLBACK
                )
                dense_backend = "unavailable"
                metadata.error = str(exc) or exc.__class__.__name__
                ranked_hits, suggestion_mode = _degraded_hits(index, raw_query, lexical_hits)
            else:
                if retriever_type == STAGE_3_DENSE:
                    ranked_hits = [hit.model_copy(update={"score_kind": "dense"}) for hit in dense_hits]
                else:
                    ranked_hits = fuse_ranked_hits(
                        lexical_hits,
                        dense_hits,
                        rrf_k=rrf_k,
                        top_k=candidate_top_k,
                    )
        metadata.retrieved_codes_by_assessment[assessment.assessment_fact_id] = [hit.record.code for hit in ranked_hits]
        confidence_reason = None
        if retriever_type == STAGE_5_HYBRID_RERANK:
            ranked_hits = rerank_hits(rerank_query, ranked_hits, top_k=candidate_top_k)
            confidence_reason = confidence_abstention_reason(rerank_query, ranked_hits)
            if ranked_hits and (
                bool(ranked_hits[0].record.mortality_only) or bool(ranked_hits[0].record.not_allowed_as_primary)
            ):
                # Do not silently replace an exact-but-non-primary concept with
                # a less relevant diagnosis from another family.
                confidence_reason = "no_safe_candidate"
        metadata.reranked_codes_by_assessment[assessment.assessment_fact_id] = [hit.record.code for hit in ranked_hits]
        if confidence_reason is not None:
            abstention_reasons.append(confidence_reason)
            metadata.abstention_reasons_by_assessment[assessment.assessment_fact_id] = confidence_reason
            continue
        if safety_enabled:
            safety_result = apply_catalog_safety(ranked_hits, final_top_k=final_top_k)
            if safety_result.abstention_reason is not None:
                abstention_reasons.append(safety_result.abstention_reason)
                metadata.abstention_reasons_by_assessment[assessment.assessment_fact_id] = (
                    safety_result.abstention_reason
                )
            selected_candidates = [(candidate.hit, candidate.warnings) for candidate in safety_result.candidates]
        else:
            selected_candidates = [(hit, ()) for hit in ranked_hits[:final_top_k]]
        for rank, (hit, warnings) in enumerate(selected_candidates, start=1):
            all_suggestions.append(
                _suggestion(
                    hit,
                    assessment,
                    rank,
                    effective,
                    warnings,
                    retrieval_mode=suggestion_mode,
                )
            )

    metadata.effective_retriever = effective
    metadata.dense_backend = dense_backend
    if degraded:
        if all_suggestions:
            if all(item.reliability == "trusted_exact" for item in all_suggestions):
                metadata.retrieval_mode = "trusted_lexical_exact"
            else:
                metadata.retrieval_mode = "lexical_only"
                all_suggestions = [
                    item.model_copy(update={"retrieval_mode": "lexical_only", "reliability": "review_only"})
                    for item in all_suggestions
                ]
            status = "degraded"
        else:
            metadata.retrieval_mode = "none"
            status = "unavailable"
    elif all_suggestions:
        status = "matched"
        metadata.retrieval_mode = "hybrid"
    else:
        status = "abstained"
        metadata.retrieval_mode = "none"
        metadata.abstention_reason = abstention_reasons[0] if abstention_reasons else "no_candidate"
    metadata.suggestions_available = bool(all_suggestions)
    if all_suggestions and abstention_reasons:
        metadata.abstention_reason = abstention_reasons[0]
    return ICDRetrievalOutput(status=status, suggestions=all_suggestions, metadata=metadata)


def _add_rrf_branch(merged, hits, branch: str, rrf_k: int) -> None:
    seen: set[str] = set()
    for hit in hits:
        record_id = hit.record.record_id
        if record_id in seen:
            continue
        seen.add(record_id)
        rank = len(seen)
        item = merged.setdefault(
            record_id,
            {
                "record": hit.record,
                "score": 0.0,
                "lexical_rank": None,
                "dense_rank": None,
                "dense_score": None,
            },
        )
        item["score"] = float(item["score"]) + (1.0 / (rrf_k + rank))
        rank_key = f"{branch}_rank"
        if item[rank_key] is None:
            item[rank_key] = rank
        if branch == "dense" and item["dense_score"] is None:
            item["dense_score"] = hit.dense_score if hit.dense_score is not None else hit.retrieval_score


def _lexical_hits(hits: Sequence[RetrievalHit]) -> list[RetrievalHit]:
    return [hit.model_copy(update={"score_kind": "lexical"}) for hit in hits]


def _suggestion(
    hit: RetrievalHit,
    assessment,
    rank: int,
    retriever: str,
    warnings=(),
    *,
    retrieval_mode: str = "hybrid",
) -> ICDSuggestion:
    record = hit.record
    flags = ICDSafetyFlags(
        mortality_only=bool(record.mortality_only),
        not_allowed_as_primary=bool(record.not_allowed_as_primary),
        discouraged_as_primary=bool(record.discouraged_as_primary),
        requires_more_specific_code=bool(record.requires_more_specific_code),
        female_specific=bool(record.female_specific),
        male_specific=bool(record.male_specific),
    )
    return ICDSuggestion(
        record_id=record.record_id,
        code=record.code,
        title=record.name_vi or record.name_en,
        retrieval_score=max(0.0, float(hit.retrieval_score)),
        score_kind=hit.score_kind,
        rank=rank,
        assessment_fact_id=assessment.assessment_fact_id,
        retriever=retriever,
        warnings=list(warnings),
        safety_flags=flags,
        provisional=assessment.assessment_type in {"working_diagnosis", "undifferentiated"},
        retrieval_mode=retrieval_mode,
        reliability=(
            "trusted_exact"
            if retrieval_mode == "trusted_lexical_exact"
            else "review_only"
            if retrieval_mode == "lexical_only"
            else "standard"
        ),
        requires_manual_confirmation=True,
    )


def _trusted_exact_hit(index: ICDCatalogIndex, query: str) -> tuple[RetrievalHit | None, bool]:
    """Return a unique catalog exact match; the boolean marks ambiguous matches."""
    normalized = normalize_exact_term(query)
    normalized_code = re.sub(r"[^A-Z0-9]", "", query.upper())
    matches = {}
    for record in index.records():
        code_match = normalized_code and normalized_code == re.sub(r"[^A-Z0-9]", "", record.code.upper())
        term_match = normalized and normalized in {
            normalize_exact_term(term) for term in (record.name_vi, record.name_en, *record.aliases_vi) if term
        }
        if code_match or term_match:
            matches[record.record_id] = record
    if len(matches) != 1:
        return None, len(matches) > 1
    record = next(iter(matches.values()))
    return (
        RetrievalHit(
            record=record,
            retrieval_score=1.0,
            score_kind="lexical",
            matched_step="trusted_catalog_exact",
            lexical_rank=1,
        ),
        False,
    )


def _degraded_hits(
    index: ICDCatalogIndex,
    query: str,
    lexical_hits: Sequence[RetrievalHit],
    *,
    minimum_score: float = 1e-9,
) -> tuple[list[RetrievalHit], str]:
    exact, ambiguous = _trusted_exact_hit(index, query)
    if exact is not None:
        return [exact], "trusted_lexical_exact"
    if ambiguous:
        return [], "none"
    fuzzy = [hit for hit in _lexical_hits(lexical_hits) if hit.retrieval_score >= minimum_score]
    return fuzzy, "lexical_only" if fuzzy else "none"
