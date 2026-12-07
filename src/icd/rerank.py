from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Sequence

from src.icd.models import ICDRecord, RetrievalHit
from src.icd.text import broad_query_reason, canonicalize_query, fold_text, text_tokens

DEFAULT_MIN_RERANK_SCORE = 0.58

_UNSPECIFIED_MARKERS = (
    "khong kem bien chung",
    "khong dac hieu",
    "khong ro",
    "khong xac dinh",
    "unspecified",
    "without complications",
)
_SUPPORTED_ONLY_MARKERS = (
    "ap xe",
    "bien chung",
    "co mu",
    "hon me",
    "khong co mu",
    "khac",
    "nhiem toan",
    "suy than",
    "thai ky",
    "tien su gia dinh",
    "tre so sinh",
)
_CAUSAL_MARKERS = (" do ", " due to ")
_CONTENT_STOPWORDS = {"and", "cua", "do", "in", "of", "the", "va", "with"}


def rerank_hits(query: str, hits: Sequence[RetrievalHit], *, top_k: int) -> list[RetrievalHit]:
    if top_k < 1:
        return []
    canonical_query = canonicalize_query(query)
    family_support = _family_support(hits)
    reranked: list[RetrievalHit] = []
    for hit in hits:
        record = hit.record
        if _exact_exclusion_conflict(canonical_query, record):
            continue
        score = _structured_score(canonical_query, hit, family_support.get(_family(record.code), 0.0))
        reranked.append(
            hit.model_copy(
                update={
                    "retrieval_score": score,
                    "score_kind": "reranked",
                    "matched_step": "structured_rerank",
                    "base_retrieval_score": hit.retrieval_score,
                    "rerank_score": score,
                }
            )
        )
    return sorted(
        reranked,
        key=lambda hit: (-hit.retrieval_score, hit.record.code, hit.record.record_id),
    )[:top_k]


def confidence_abstention_reason(
    query: str,
    hits: Sequence[RetrievalHit],
    *,
    min_score: float = DEFAULT_MIN_RERANK_SCORE,
) -> str | None:
    broad_reason = broad_query_reason(canonicalize_query(query))
    if broad_reason is not None:
        return broad_reason
    if not hits or hits[0].retrieval_score < min_score:
        return "no_confident_match"
    return None


def _structured_score(query: str, hit: RetrievalHit, family_support: float) -> float:
    record = hit.record
    query_folded = fold_text(query)
    query_tokens = set(text_tokens(query))
    targets = [record.name_vi, *record.aliases_vi]
    if record.name_en:
        targets.append(record.name_en)
    target_scores = [_target_similarity(query_folded, query_tokens, target) for target in targets if target]
    text_score = max(target_scores, default=0.0)

    exact_bonus = 0.0
    if query_folded == fold_text(record.code) or query_folded == fold_text(record.code_normalized):
        exact_bonus = 0.5
    elif any(query_folded == fold_text(target) for target in targets if target):
        exact_bonus = 0.35
    elif hit.matched_step == "exact_name":
        exact_bonus = 0.25

    branch_score = 0.0
    if hit.lexical_rank is not None:
        branch_score += 0.12 / math.sqrt(hit.lexical_rank)
    if hit.dense_rank is not None:
        branch_score += 0.12 / math.sqrt(hit.dense_rank)

    modifier_adjustment = _modifier_adjustment(query_folded, record)
    exclusion_adjustment = _partial_exclusion_adjustment(query_tokens, record)
    hierarchy_bonus = min(0.12, family_support * 0.03)
    return max(
        0.0,
        text_score + exact_bonus + branch_score + modifier_adjustment + exclusion_adjustment + hierarchy_bonus,
    )


def _target_similarity(query_folded: str, query_tokens: set[str], target: str) -> float:
    target_folded = fold_text(target)
    target_tokens = set(text_tokens(target))
    if not query_tokens or not target_tokens:
        return 0.0
    overlap = query_tokens & target_tokens
    coverage = len(overlap) / len(query_tokens)
    precision = len(overlap) / len(target_tokens)
    phrase = 1.0 if query_folded == target_folded else 0.9 if query_folded in target_folded else 0.0
    return 0.55 * coverage + 0.25 * precision + 0.20 * phrase


def _modifier_adjustment(query_folded: str, record: ICDRecord) -> float:
    title = f" {fold_text(record.name_vi)} "
    query = f" {query_folded} "
    query_has_relation = " kem " in query or any(marker in query for marker in _CAUSAL_MARKERS)
    query_has_specificity = any(marker in query for marker in _SUPPORTED_ONLY_MARKERS) or query_has_relation
    adjustment = 0.0
    unspecified_title = any(marker in title for marker in _UNSPECIFIED_MARKERS)
    if unspecified_title and not query_has_specificity:
        adjustment += 0.14
    negative_complication = "khong kem bien chung" in title or "without complications" in title
    unsupported = sum(
        1
        for marker in _SUPPORTED_ONLY_MARKERS
        if marker in title
        and marker not in query
        and not (marker == "bien chung" and negative_complication)
        # "khác và/hoặc không xác định" is the catalog's unspecified leaf,
        # not positive support for a clinically distinct "other" subtype.
        and not (marker == "khac" and unspecified_title)
    )
    if any(marker in title for marker in _CAUSAL_MARKERS) and not query_has_relation:
        unsupported += 1
    adjustment -= min(0.56, unsupported * 0.28)
    return adjustment


def _family_support(hits: Sequence[RetrievalHit]) -> dict[str, float]:
    support: dict[str, float] = defaultdict(float)
    for hit in hits:
        family = _family(hit.record.code)
        if hit.lexical_rank is not None:
            support[family] += 1.0 / math.sqrt(hit.lexical_rank)
        if hit.dense_rank is not None:
            support[family] += 1.0 / math.sqrt(hit.dense_rank)
    return dict(support)


def _family(code: str) -> str:
    return code.replace(".", "")[:3].upper()


def _exact_exclusion_conflict(query: str, record: ICDRecord) -> bool:
    query_folded = fold_text(query)
    if query_folded in {fold_text(record.code), fold_text(record.code_normalized)}:
        return False
    for term in record.exclusion_terms:
        term_folded = _comparable_exclusion(term)
        content_tokens = [token for token in term_folded.split() if token not in _CONTENT_STOPWORDS]
        if len(content_tokens) >= 2 and query_folded == term_folded:
            return True
    return False


def _partial_exclusion_adjustment(query_tokens: set[str], record: ICDRecord) -> float:
    strongest = 0.0
    for term in record.exclusion_terms:
        term_tokens = set(text_tokens(term))
        if len(term_tokens) < 2:
            continue
        coverage = len(query_tokens & term_tokens) / len(term_tokens)
        strongest = max(strongest, coverage)
    return -0.35 if strongest >= 0.5 else 0.0


def _comparable_exclusion(term: str) -> str:
    without_code_references = re.sub(
        r"\(?\b[A-Z]\d{2}(?:\.\d+)?(?:\s*[-–]\s*[A-Z]?\d{2}(?:\.\d+)?)?[.*†-]*\)?",
        " ",
        term,
        flags=re.IGNORECASE,
    )
    return fold_text(without_code_references).strip(" -:;,.")
