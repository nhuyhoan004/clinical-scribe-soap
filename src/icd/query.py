from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from src.extraction.models import ClinicalFact
from src.extraction.semantic_vi import mention_scope
from src.icd.models import (
    ICDModifierCategory,
    ICDRetrievalQuery,
    ICDValidatedModifier,
)
from src.icd.text import canonicalize_query
from src.icd.text_normalization import fold_text, normalize_whitespace

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODIFIER_CONFIG_PATH = PROJECT_ROOT / "config" / "icd10_modifiers_vi.json"


class _FallbackModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ICDModifierCandidate(_FallbackModel):
    category: ICDModifierCategory
    quote: str = Field(min_length=1)


class ICDQueryFallbackItem(_FallbackModel):
    assessment_fact_id: str = Field(min_length=1)
    modifiers: list[ICDModifierCandidate] = Field(default_factory=list)


class ICDQueryFallbackOutput(_FallbackModel):
    assessments: list[ICDQueryFallbackItem] = Field(default_factory=list)


def prepare_retrieval_query(fact: ClinicalFact) -> ICDRetrievalQuery:
    concept = canonicalize_query(fact.concept)
    scoped_context = _scoped_context(fact)
    modifiers = extract_grounded_modifiers(scoped_context)
    modifier_text = " ".join(modifier.quote for modifier in modifiers)
    context_adds_information = fold_text(scoped_context) != fold_text(concept)
    dense_text = concept
    if context_adds_information:
        dense_text = normalize_whitespace(f"{concept}. Ngữ cảnh đã xác thực: {scoped_context}")
    rerank_text = normalize_whitespace(f"{concept} {modifier_text}")
    return ICDRetrievalQuery(
        assessment_fact_id=fact.fact_id,
        concept=concept,
        scoped_context=scoped_context or concept,
        validated_modifiers=modifiers,
        lexical_text=concept,
        dense_text=dense_text,
        rerank_text=rerank_text,
        strategy="deterministic_context" if context_adds_information or modifiers else "concept_only",
    )


def prepare_concept_only_query(fact: ClinicalFact) -> ICDRetrievalQuery:
    """Build the backward-compatible query used by callers without prepared context."""
    concept = canonicalize_query(fact.concept)
    return ICDRetrievalQuery(
        assessment_fact_id=fact.fact_id,
        concept=concept,
        scoped_context=concept,
        validated_modifiers=[],
        lexical_text=concept,
        dense_text=concept,
        rerank_text=concept,
        strategy="concept_only",
    )


def apply_llm_fallback(
    prepared: dict[str, ICDRetrievalQuery],
    output: ICDQueryFallbackOutput,
) -> dict[str, ICDRetrievalQuery]:
    updated = dict(prepared)
    for item in output.assessments:
        query = updated.get(item.assessment_fact_id)
        if query is None:
            continue
        validated = list(query.validated_modifiers)
        seen = {(modifier.category, fold_text(modifier.quote)) for modifier in validated}
        for candidate in item.modifiers:
            exact_quote = _exact_substring(query.scoped_context, candidate.quote)
            if exact_quote is None or not _category_polarity_is_safe(candidate.category, exact_quote):
                continue
            key = (candidate.category, fold_text(exact_quote))
            if key not in seen:
                seen.add(key)
                validated.append(ICDValidatedModifier(category=candidate.category, quote=exact_quote))
        if len(validated) == len(query.validated_modifiers):
            continue
        modifier_text = " ".join(modifier.quote for modifier in validated)
        updated[item.assessment_fact_id] = query.model_copy(
            update={
                "validated_modifiers": validated,
                "rerank_text": normalize_whitespace(f"{query.concept} {modifier_text}"),
                "dense_text": normalize_whitespace(
                    f"{query.concept}. Ngữ cảnh đã xác thực: {query.scoped_context}. "
                    f"Thuộc tính đã xác thực: {modifier_text}"
                ),
                "strategy": "llm_fallback",
            }
        )
    return updated


def build_fallback_prompt(queries: list[ICDRetrievalQuery]) -> str:
    payload = [
        {
            "assessment_fact_id": query.assessment_fact_id,
            "concept": query.concept,
            "scoped_context": query.scoped_context,
        }
        for query in queries
    ]
    return (
        "Chọn các thuộc tính cần thiết để tra cứu ICD-10. Chỉ sao chép nguyên văn quote từ "
        "scoped_context; không thêm chẩn đoán, biến chứng, quan hệ nhân quả hay thông tin không có "
        "trong nguồn. Category chỉ được là type, acuity, severity, complication, "
        "absence_of_complication, anatomical_site, laterality, organism, cause, pregnancy, "
        "neonatal. Nếu không có thuộc tính phù hợp, trả modifiers rỗng.\n\n"
        f"INPUT:\n{json.dumps(payload, ensure_ascii=False)}"
    )


def has_additional_context(query: ICDRetrievalQuery) -> bool:
    concept_tokens = set(fold_text(query.concept).split())
    context_tokens = set(fold_text(query.scoped_context).split())
    return bool(context_tokens - concept_tokens)


def extract_grounded_modifiers(context: str) -> list[ICDValidatedModifier]:
    matches: list[tuple[ICDModifierCategory, int, int, str]] = []
    seen_spans: set[tuple[str, int, int]] = set()
    for category, patterns in load_modifier_patterns():
        for pattern in patterns:
            for match in pattern.finditer(context):
                quote = normalize_whitespace(match.group(0))
                key = (category, match.start(), match.end())
                if quote and key not in seen_spans:
                    seen_spans.add(key)
                    matches.append((category, match.start(), match.end(), quote))
    absence_spans = [(start, end) for category, start, end, _ in matches if category == "absence_of_complication"]
    result = [
        ICDValidatedModifier(category=category, quote=quote)
        for category, start, end, quote in sorted(matches, key=lambda item: (item[1], item[2]))
        if not (
            category == "complication"
            and any(start >= absence_start and end <= absence_end for absence_start, absence_end in absence_spans)
        )
    ]
    return result


@lru_cache(maxsize=4)
def load_modifier_patterns(
    path: str | Path = DEFAULT_MODIFIER_CONFIG_PATH,
) -> tuple[tuple[ICDModifierCategory, tuple[re.Pattern[str], ...]], ...]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = []
    for item in payload.get("entries", []):
        category = item["category"]
        patterns = tuple(re.compile(pattern, re.IGNORECASE) for pattern in item.get("patterns", []))
        entries.append((category, patterns))
    return tuple(entries)


def _scoped_context(fact: ClinicalFact) -> str:
    context = _strip_code_owned_claim_wrapper(normalize_whitespace(fact.text))
    for evidence in fact.evidence:
        if evidence.quote.casefold() in context.casefold():
            scoped = mention_scope(context, evidence.quote)
            if scoped:
                return normalize_whitespace(scoped)
    # Grounding may normalize the subject in fact.text (for example, ``anh`` ->
    # ``bệnh nhân``), so the raw claim evidence no longer matches verbatim even
    # though the code-owned concept remains present. Scope around that concept
    # to retain grounded site/laterality without leaking a neighbouring claim.
    if fact.concept.casefold() in context.casefold():
        scoped = mention_scope(context, fact.concept)
        if scoped:
            normalized_scope = normalize_whitespace(scoped)
            return (
                canonicalize_query(fact.concept)
                if normalized_scope.casefold() == fact.concept.casefold()
                else normalized_scope
            )
    # Neither raw evidence nor the code-owned concept matches fact.text.
    return canonicalize_query(fact.concept)


def _strip_code_owned_claim_wrapper(text: str) -> str:
    return re.sub(
        r"^(?:Bệnh nhân|Khám ghi nhận|Bác sĩ đánh giá|Bác sĩ dự kiến)\s+",
        "",
        text,
        count=1,
        flags=re.IGNORECASE,
    ).strip()


def _exact_substring(context: str, candidate: str) -> str | None:
    clean = normalize_whitespace(candidate)
    if not clean:
        return None
    match = re.search(re.escape(clean), context, flags=re.IGNORECASE)
    return context[match.start() : match.end()] if match else None


def _category_polarity_is_safe(category: ICDModifierCategory, quote: str) -> bool:
    folded = fold_text(quote)
    if any(cue in folded for cue in ("da khoi", "history of", "resolved", "tien su", "truoc day")):
        return False
    absence_cue = any(cue in folded for cue in ("khong", "chua co", "without", "no "))
    if category == "complication" and "bien chung" in folded and absence_cue:
        return False
    if category == "absence_of_complication":
        return "bien chung" in folded and absence_cue
    return True
