from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from src.config import get_settings
from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence
from src.icd.dense import DenseRetrieverStrategy
from src.icd.index import ICDCatalogIndex
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult, ICDRetrievalMetadata, ICDRetrievalOutput
from src.icd.retrieval import DEFAULT_ICD_RETRIEVER, retrieve_icd_suggestions

_LEADING_LIST_MARKER_RE = re.compile(r"^\s*(?:(?:[-*•]+)|(?:\d+[.)]))\s*")


def manual_assessment_facts(assessment: str) -> ClinicalFactsOutput:
    """Convert clinician-authored A lines into provisional, traceable facts.

    This boundary never reads the transcript and never infers a diagnosis. Each
    non-empty line is queried exactly as the clinician wrote it.
    """

    lines: list[str] = []
    seen: set[str] = set()
    for raw_line in assessment.splitlines():
        line = _LEADING_LIST_MARKER_RE.sub("", raw_line).strip()
        normalized = line.casefold()
        if not line or normalized in seen:
            continue
        seen.add(normalized)
        lines.append(line)

    facts: list[ClinicalFact] = []
    for index, line in enumerate(lines, start=1):
        digest = hashlib.sha256(f"{index}\0{line}".encode()).hexdigest()[:16]
        review_key = f"manual_assessment:{digest}"
        facts.append(
            ClinicalFact(
                fact_id=f"manual_a_{digest}",
                category="assessment",
                concept=line,
                text=line,
                assertion="present",
                temporality="current",
                assessment_type="working_diagnosis",
                evidence=[
                    FactEvidence(
                        turn_index=0,
                        quote=line,
                        provenance="clinician_review",
                        review_key=review_key,
                    )
                ],
            )
        )
    return ClinicalFactsOutput(facts=facts)


def retrieve_manual_assessment_icd(
    assessment: str,
    *,
    catalog: ICDCatalogIndex | None = None,
    dense_strategy: DenseRetrieverStrategy | None = None,
    final_top_k: int | None = None,
    retrieval_top_k: int = 50,
) -> ICDRetrievalOutput:
    """Retrieve provisional ICD suggestions for assessment text entered by a clinician."""

    facts = manual_assessment_facts(assessment)
    if not facts.facts:
        return ICDRetrievalOutput(
            status="not_run",
            suggestions=[],
            metadata=ICDRetrievalMetadata(
                requested_retriever=DEFAULT_ICD_RETRIEVER,
                effective_retriever="not_run",
                dense_backend="not_run",
            ),
        )
    eligibility = _manual_eligibility(facts.facts)
    index = catalog or ICDCatalogIndex.ensure()
    return retrieve_icd_suggestions(
        eligibility,
        facts,
        index,
        dense_strategy=dense_strategy,
        retriever_type=DEFAULT_ICD_RETRIEVER,
        final_top_k=final_top_k or get_settings().icd_final_top_k,
        retrieval_top_k=retrieval_top_k,
    )


def _manual_eligibility(facts: Sequence[ClinicalFact]) -> ICDEligibilityOutput:
    if not facts:
        return ICDEligibilityOutput(status="no_assessment")
    return ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id=fact.fact_id,
                assessment_type="working_diagnosis",
                query_concept=fact.concept,
                warning="Assessment do bác sĩ nhập thủ công; bác sĩ chọn hoặc bỏ mã ICD khi duyệt note.",
                reason="Assessment do bác sĩ nhập đủ điều kiện tra cứu ICD tạm thời.",
            )
            for fact in facts
        ],
    )


__all__ = ["manual_assessment_facts", "retrieve_manual_assessment_icd"]
