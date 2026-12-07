from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver

from src.completeness import DEFAULT_TEMPLATE_PATH
from src.completeness.models import CompletenessTemplate, EventCompletenessOutput
from src.config import get_settings
from src.extraction.event_models import ClinicalEventsOutput
from src.extraction.extractor import ClinicalEventExtractor, StructuredEventLLM
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE
from src.guardrails.policy import AIPurposePolicy
from src.icd.dense import DenseRetrieverStrategy
from src.icd.index import ICDCatalogIndex
from src.icd.retrieval import DEFAULT_ICD_RETRIEVER
from src.llm.config_file import load_llm_config
from src.llm.gateway import LLMGateway
from src.soap.composer import HybridSOAPComposer, SOAPComposer, StructuredSOAPLLM
from src.transcript.language import (
    TranscriptLanguageValidation,
    validate_vietnamese_transcript,
)
from src.workflow.nodes import (
    assess_icd_eligibility_node,
    build_review_package_node,
    compose_safe_partial_soap_node,
    compose_soap_node,
    detect_missing_fields_node,
    enforce_transcript_policy_node,
    extract_clinical_events_node,
    finalize_icd_not_run_node,
    generate_clarification_questions_node,
    normalize_transcript_node,
    request_actionable_review_node,
    request_clarification_node,
    retrieve_icd_node,
    route_clinical_events_node,
)
from src.workflow.nodes.icd import ICDQueryLLM, ICDRetrieverService
from src.workflow.state import ClinicalNoteState


class _DeterministicInjectedPolicy(AIPurposePolicy):
    """Test/service-injection adapter; explicit policies should be supplied for classifier tests."""

    async def _classify(self, content: str, *, purpose: str, safety_identifier: str | None):
        from src.guardrails.models import GuardrailDecision

        return GuardrailDecision(allowed=True, source="classifier")


def build_clinical_note_graph(
    *,
    event_extractor: ClinicalEventExtractor | None = None,
    llm_gateway: StructuredEventLLM | None = None,
    language_validator: Callable[[str], TranscriptLanguageValidation] = validate_vietnamese_transcript,
    completeness_checker: Callable[
        [ClinicalEventsOutput, CompletenessTemplate],
        EventCompletenessOutput,
    ]
    | None = None,
    soap_composer: SOAPComposer | HybridSOAPComposer | None = None,
    soap_llm_gateway: StructuredSOAPLLM | None = None,
    purpose_policy: AIPurposePolicy | None = None,
    icd_retriever: ICDRetrieverService | None = None,
    catalog: ICDCatalogIndex | object | None = None,
    dense_strategy: DenseRetrieverStrategy | None = None,
    retriever_type: str = DEFAULT_ICD_RETRIEVER,
    final_top_k: int = 10,
    retrieval_top_k: int = 50,
    icd_query_gateway: ICDQueryLLM | None = None,
    enable_llm_query_fallback: bool | None = None,
    include_icd: bool = True,
    review_mode: Literal["draft_first", "interactive", "auto_safe_partial"] = "draft_first",
    phase_observer: Callable[[str, float, dict[str, object]], None] | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Build the clinical graph with runtime services held outside state.

    Set ``include_icd=False`` for SOAP-only evaluation runs that must not use
    the application database or ICD retrieval service.
    """

    if review_mode not in {"draft_first", "interactive", "auto_safe_partial"}:
        raise ValueError(f"Unsupported review_mode: {review_mode}")

    try:
        from langgraph.graph import END, StateGraph
    except ImportError as exc:
        raise RuntimeError(
            "LangGraph is required for the canonical clinical workflow; install the configured dependency."
        ) from exc

    settings = get_settings()
    llm_config = load_llm_config(settings.llm_config_path)
    if event_extractor is None:
        event_extractor = ClinicalEventExtractor(
            gateway=llm_gateway or LLMGateway(),
            batch_turn_limit=llm_config.get("extraction_batch_turn_limit", 12),
            max_concurrency=llm_config.get("extraction_max_concurrency", 2),
            recovery_mode=str(llm_config.get("extraction_recovery_mode", "blocking")),
            latency_budget_seconds=llm_config.get("extraction_latency_budget_seconds"),
            phase_observer=phase_observer,
        )
    if soap_composer is None:
        soap_mode = str(llm_config.get("soap_composer_mode", "hybrid"))
        if soap_mode == "deterministic":
            soap_composer = SOAPComposer()
        elif soap_mode == "hybrid":
            soap_composer = HybridSOAPComposer(gateway=soap_llm_gateway or LLMGateway())
        else:
            raise ValueError("soap_composer_mode must be deterministic or hybrid")
    if purpose_policy is None:
        if settings.app_env == "test" or llm_gateway is not None:
            purpose_policy = _DeterministicInjectedPolicy()
        else:
            purpose_policy = AIPurposePolicy(
                LLMGateway(
                    retries=0,
                    timeout_seconds=settings.guardrail_timeout_seconds,
                    allow_fallback_provider=False,
                )
            )

    graph = StateGraph(ClinicalNoteState)

    def observe_phase(phase: str, started: float, metadata: dict[str, object]) -> None:
        if phase_observer is None:
            return
        try:
            phase_observer(phase, (perf_counter() - started) * 1000, metadata)
        except Exception:
            return

    async def configured_normalize(state: ClinicalNoteState):
        return await normalize_transcript_node(
            state,
            language_validator=language_validator,
        )

    async def configured_policy(state: ClinicalNoteState):
        return await enforce_transcript_policy_node(state, policy=purpose_policy)

    async def configured_extract(state: ClinicalNoteState):
        return await extract_clinical_events_node(state, extractor=event_extractor)

    def template_path_for(state: ClinicalNoteState) -> Path | None:
        """Select the completeness template for this run's review profile.

        The profile travels in state, so one compiled graph serves both. `strict`
        returns None on purpose: the node then resolves its own untouched default.
        """

        if (state.get("review_profile") or DEFAULT_REVIEW_PROFILE) != "minimal":
            return None
        configured = Path(settings.completeness_template_path_minimal)
        # Resolve beside the packaged default so the worker does not depend on cwd.
        return configured if configured.is_absolute() else DEFAULT_TEMPLATE_PATH.parent / configured.name

    async def configured_completeness(state: ClinicalNoteState):
        started = perf_counter()
        result = await detect_missing_fields_node(
            state,
            template_path=template_path_for(state),
            completeness_checker=completeness_checker,
        )
        observe_phase(
            "completeness",
            started,
            {
                "has_blocking_missing_fields": bool(result.get("has_blocking_missing_fields")),
                "has_blocking_review_items": bool(result.get("has_blocking_review_items")),
            },
        )
        return result

    async def configured_soap(state: ClinicalNoteState):
        started = perf_counter()
        result = await compose_soap_node(state, composer=soap_composer)
        output = result.get("soap_output")
        observe_phase(
            "soap",
            started,
            {
                "route": "final",
                "generation_mode": getattr(output, "generation_mode", None),
                "status": result.get("workflow_status"),
            },
        )
        return result

    async def configured_safe_partial_soap(state: ClinicalNoteState):
        started = perf_counter()
        result = await compose_safe_partial_soap_node(state, composer=soap_composer)
        output = result.get("soap_output")
        observe_phase(
            "soap",
            started,
            {
                "route": "safe_partial",
                "generation_mode": getattr(output, "generation_mode", None),
                "status": result.get("workflow_status"),
            },
        )
        return result

    def configured_route_after_completeness(state: ClinicalNoteState) -> str:
        if review_mode in {"draft_first", "auto_safe_partial"} and (
            state.get("has_blocking_missing_fields") or state.get("has_blocking_review_items")
        ):
            return "compose_safe_partial"
        return route_after_completeness(state)

    async def configured_retrieve(state: ClinicalNoteState):
        return await retrieve_icd_node(
            state,
            retriever=icd_retriever,
            catalog=catalog,
            dense_strategy=dense_strategy,
            retriever_type=retriever_type,
            final_top_k=final_top_k,
            retrieval_top_k=retrieval_top_k,
            query_gateway=icd_query_gateway,
            enable_llm_query_fallback=enable_llm_query_fallback,
        )

    graph.add_node("enforce_policy", configured_policy)
    graph.add_node("normalize_transcript", configured_normalize)
    graph.add_node("extract_clinical_events", configured_extract)
    graph.add_node("route_clinical_events", route_clinical_events_node)
    graph.add_node("detect_missing_fields", configured_completeness)
    graph.add_node("request_actionable_review", request_actionable_review_node)
    graph.add_node(
        "generate_clarification_questions",
        generate_clarification_questions_node,
    )
    graph.add_node("request_clarification", request_clarification_node)
    graph.add_node("compose_soap", configured_soap)
    graph.add_node("compose_safe_partial", configured_safe_partial_soap)
    if include_icd:
        graph.add_node("assess_icd_eligibility", assess_icd_eligibility_node)
        graph.add_node("finalize_icd_not_run", finalize_icd_not_run_node)
        graph.add_node("retrieve_icd", configured_retrieve)
        graph.add_node("build_review_package", build_review_package_node)

    graph.set_entry_point("enforce_policy")
    graph.add_conditional_edges(
        "enforce_policy",
        route_after_policy,
        {
            "policy_review_required": END,
            "normalize_transcript": "normalize_transcript",
        },
    )
    graph.add_conditional_edges(
        "normalize_transcript",
        route_after_normalization,
        {
            "unsupported_language": END,
            "extract_clinical_events": "extract_clinical_events",
        },
    )
    graph.add_conditional_edges(
        "extract_clinical_events",
        route_after_extraction,
        {
            "extraction_failed": END,
            "route_clinical_events": "route_clinical_events",
        },
    )
    graph.add_edge("route_clinical_events", "detect_missing_fields")
    graph.add_conditional_edges(
        "detect_missing_fields",
        configured_route_after_completeness,
        {
            "request_actionable_review": "request_actionable_review",
            "generate_clarification_questions": "generate_clarification_questions",
            "compose_soap": "compose_soap",
            "compose_safe_partial": "compose_safe_partial",
        },
    )
    if include_icd:
        graph.add_conditional_edges(
            "compose_safe_partial",
            route_after_soap,
            {
                "workflow_end": END,
                "assess_icd_eligibility": "assess_icd_eligibility",
            },
        )
    else:
        graph.add_edge("compose_safe_partial", END)
    graph.add_conditional_edges(
        "request_actionable_review",
        route_after_actionable_review,
        {
            "route_clinical_events": "route_clinical_events",
            "workflow_end": END,
        },
    )
    graph.add_edge("generate_clarification_questions", "request_clarification")
    graph.add_conditional_edges(
        "request_clarification",
        route_after_clarification,
        {
            "normalize_transcript": "normalize_transcript",
            "route_clinical_events": "route_clinical_events",
            "compose_soap": "compose_soap",
            "workflow_end": END,
        },
    )
    if include_icd:
        graph.add_conditional_edges(
            "compose_soap",
            route_after_soap,
            {
                "workflow_end": END,
                "assess_icd_eligibility": "assess_icd_eligibility",
            },
        )
        graph.add_conditional_edges(
            "assess_icd_eligibility",
            route_after_eligibility,
            {
                "finalize_icd_not_run": "finalize_icd_not_run",
                "retrieve_icd": "retrieve_icd",
            },
        )
        graph.add_edge("finalize_icd_not_run", "build_review_package")
        graph.add_edge("retrieve_icd", "build_review_package")
        graph.add_edge("build_review_package", END)
    else:
        graph.add_edge("compose_soap", END)
    return graph.compile(checkpointer=checkpointer)


def route_after_policy(state: ClinicalNoteState) -> str:
    if state.get("workflow_status") == "policy_review_required":
        return "policy_review_required"
    return "normalize_transcript"


def route_after_extraction(state: ClinicalNoteState) -> str:
    if state.get("extraction_status") == "failed" or state.get("workflow_status") == "extraction_failed":
        return "extraction_failed"
    return "route_clinical_events"


def route_after_normalization(state: ClinicalNoteState) -> str:
    if state.get("workflow_status") == "unsupported_language":
        return "unsupported_language"
    return "extract_clinical_events"


def route_after_completeness(state: ClinicalNoteState) -> str:
    if state.get("has_blocking_missing_fields"):
        return "generate_clarification_questions"
    if state.get("has_blocking_review_items"):
        return "request_actionable_review"
    return "compose_soap"


def route_after_actionable_review(state: ClinicalNoteState) -> str:
    if state.get("workflow_status") == "actionable_review_exhausted":
        return "workflow_end"
    return "route_clinical_events"


def route_after_soap(state: ClinicalNoteState) -> str:
    if state.get("workflow_status") in {"needs_clarification", "soap_failed", "no_usable_facts"}:
        return "workflow_end"
    return "assess_icd_eligibility"


def route_after_clarification(state: ClinicalNoteState) -> str:
    status = state.get("workflow_status")
    if status == "processing":
        return "normalize_transcript"
    if status == "facts_extracted":
        return "route_clinical_events"
    if status == "ready_for_soap":
        return "compose_soap"
    return "workflow_end"


def route_after_eligibility(state: ClinicalNoteState) -> str:
    eligibility = state.get("icd_eligibility")
    if isinstance(eligibility, dict):
        return "retrieve_icd" if eligibility.get("status") == "eligible" else "finalize_icd_not_run"
    return "retrieve_icd" if getattr(eligibility, "status", None) == "eligible" else "finalize_icd_not_run"
