from __future__ import annotations

import asyncio
from typing import Protocol, TypeVar

from pydantic import BaseModel

from src.extraction.models import ClinicalFactsOutput
from src.icd.config import load_icd_retrieval_config
from src.icd.dense import DenseRetrieverStrategy
from src.icd.eligibility import assess_icd_eligibility
from src.icd.index import ICDCatalogIndex
from src.icd.models import (
    ICDEligibilityOutput,
    ICDRetrievalMetadata,
    ICDRetrievalOutput,
    ICDRetrievalQuery,
)
from src.icd.postgres_dense import ApplicationDatabaseUnavailableError
from src.icd.query import (
    ICDQueryFallbackOutput,
    apply_llm_fallback,
    build_fallback_prompt,
    has_additional_context,
    prepare_retrieval_query,
)
from src.icd.retrieval import (
    DEFAULT_ICD_RETRIEVER,
    STAGE_5_HYBRID_RERANK,
    retrieve_icd_suggestions,
)
from src.llm.gateway import LLMGateway
from src.llm.request import LLMRequest
from src.transcript.models import TranscriptNormalizationResult
from src.workflow.state import ClinicalNoteState

T = TypeVar("T", bound=BaseModel)


class ICDQueryLLM(Protocol):
    async def structured(self, prompt: str, output_schema: type[T]) -> T: ...


class ICDRetrieverService(Protocol):
    def retrieve(
        self,
        eligibility: ICDEligibilityOutput,
        facts: ClinicalFactsOutput,
        *,
        catalog: ICDCatalogIndex | object | None,
        dense_strategy: DenseRetrieverStrategy | None,
        retriever_type: str,
        final_top_k: int,
        retrieval_top_k: int,
        prepared_queries: dict[str, ICDRetrievalQuery] | None = None,
    ) -> ICDRetrievalOutput:
        """Return catalog-grounded suggestions without mutating workflow state."""


def _facts_from_state(value: object) -> ClinicalFactsOutput | None:
    if isinstance(value, ClinicalFactsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalFactsOutput.model_validate(value)
    return None


def _normalization_from_state(value: object) -> TranscriptNormalizationResult | None:
    if isinstance(value, TranscriptNormalizationResult):
        return value
    if isinstance(value, dict):
        return TranscriptNormalizationResult.model_validate(value)
    return None


async def assess_icd_eligibility_node(state: ClinicalNoteState) -> dict:
    facts = _facts_from_state(state.get("clinical_facts"))
    normalization = _normalization_from_state(state.get("normalization"))
    eligibility = (
        assess_icd_eligibility(facts, normalization)
        if facts is not None and normalization is not None
        else ICDEligibilityOutput(status="no_assessment")
    )
    return {
        "icd_eligibility": eligibility,
        "icd_suggestions": [],
        "icd_retrieval_status": "not_run",
    }


async def finalize_icd_not_run_node(state: ClinicalNoteState) -> dict:
    return {
        "icd_suggestions": [],
        "icd_retrieval_status": "not_run",
        "icd_retrieval_metadata": ICDRetrievalMetadata(
            requested_retriever=DEFAULT_ICD_RETRIEVER,
            effective_retriever="not_run",
            dense_backend="not_run",
        ),
        "workflow_status": "ready_for_review",
    }


async def retrieve_icd_node(
    state: ClinicalNoteState,
    *,
    retriever: ICDRetrieverService | None = None,
    catalog: ICDCatalogIndex | object | None = None,
    dense_strategy: DenseRetrieverStrategy | None = None,
    retriever_type: str = DEFAULT_ICD_RETRIEVER,
    final_top_k: int = 10,
    retrieval_top_k: int = 50,
    query_gateway: ICDQueryLLM | None = None,
    enable_llm_query_fallback: bool | None = None,
) -> dict:
    eligibility = state.get("icd_eligibility")
    if isinstance(eligibility, dict):
        eligibility = ICDEligibilityOutput.model_validate(eligibility)
    facts = _facts_from_state(state.get("clinical_facts"))
    if not isinstance(eligibility, ICDEligibilityOutput) or facts is None:
        return await finalize_icd_not_run_node(state)

    prepared_queries = {
        fact.fact_id: prepare_retrieval_query(fact) for fact in facts.facts if fact.category == "assessment"
    }

    def run_retrieval(queries: dict[str, ICDRetrievalQuery]) -> ICDRetrievalOutput:
        index = catalog
        if retriever is None and index is None:
            index = ICDCatalogIndex.ensure()
        if retriever is not None:
            return retriever.retrieve(
                eligibility,
                facts,
                catalog=index,
                dense_strategy=dense_strategy,
                retriever_type=retriever_type,
                final_top_k=final_top_k,
                retrieval_top_k=retrieval_top_k,
                prepared_queries=queries,
            )
        return retrieve_icd_suggestions(
            eligibility,
            facts,
            index,
            dense_strategy=dense_strategy,
            retriever_type=retriever_type,
            final_top_k=final_top_k,
            retrieval_top_k=retrieval_top_k,
            prepared_queries=queries,
        )

    try:
        output = await asyncio.to_thread(run_retrieval, prepared_queries)
    except ApplicationDatabaseUnavailableError:
        raise
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        errors = [*state.get("errors", []), f"Tra cứu ICD thất bại: {message}"]
        return {
            "icd_suggestions": [],
            "icd_retrieval_status": "failed",
            "icd_retrieval_metadata": ICDRetrievalMetadata(
                requested_retriever=retriever_type,
                effective_retriever="failed",
                dense_backend="unknown",
                error=message,
            ),
            "workflow_status": "ready_for_review",
            "errors": errors,
        }

    fallback_ids = [
        assessment_id
        for assessment_id, reason in output.metadata.abstention_reasons_by_assessment.items()
        if reason in {"no_confident_match", "insufficient_specificity"}
        and assessment_id in prepared_queries
        and has_additional_context(prepared_queries[assessment_id])
    ]
    fallback_config = load_icd_retrieval_config().query_fallback
    fallback_enabled = fallback_config.enabled if enable_llm_query_fallback is None else enable_llm_query_fallback
    if fallback_enabled and retriever_type == STAGE_5_HYBRID_RERANK and fallback_ids and output.status != "degraded":
        try:
            gateway = query_gateway or LLMGateway(
                retries=fallback_config.retries,
                timeout_seconds=fallback_config.timeout_seconds,
                allow_fallback_provider=False,
            )
            fallback_prompt = build_fallback_prompt([prepared_queries[item] for item in fallback_ids])
            instructions, untrusted_input = fallback_prompt.split("\n\nINPUT:\n", 1)
            request = LLMRequest(
                instructions=instructions,
                user_content=untrusted_input,
                purpose="icd_modifier_extraction",
                stage="icd_query_fallback",
                safety_identifier=state.get("safety_identifier"),
            )
            provider_input = request if isinstance(gateway, LLMGateway) else fallback_prompt
            fallback_output = await gateway.structured(
                provider_input,
                ICDQueryFallbackOutput,
            )
            enriched = apply_llm_fallback(prepared_queries, fallback_output)
            changed = any(enriched[item].strategy == "llm_fallback" for item in fallback_ids if item in enriched)
            if changed:
                output = await asyncio.to_thread(run_retrieval, enriched)
            output.metadata.llm_query_fallback_used = True
        except Exception as exc:
            output.metadata.llm_query_fallback_used = True
            output.metadata.llm_query_fallback_error = exc.__class__.__name__

    return {
        "icd_suggestions": output.suggestions,
        "icd_retrieval_status": output.status,
        "icd_retrieval_metadata": output.metadata,
        "workflow_status": "ready_for_review",
    }
