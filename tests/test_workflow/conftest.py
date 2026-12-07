from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langgraph.checkpoint.serde.event_hooks import (
    SerdeEvent,
    register_serde_event_listener,
)

import src.workflow.graph as workflow_graph
import src.workflow.nodes.icd as icd_node
import src.workflow.nodes.normalize as normalize_node
from src.icd.models import ICDRetrievalOutput
from src.soap import SOAPComposer
from src.workflow.graph import build_clinical_note_graph
from src.workflow.run_hitl import create_hitl_checkpointer


@dataclass
class IsolatedICDRetriever:
    calls: int = 0

    def retrieve(self, *args: Any, retriever_type: str, **kwargs: Any) -> ICDRetrievalOutput:
        self.calls += 1
        return ICDRetrievalOutput(
            status="abstained",
            suggestions=[],
            metadata={
                "requested_retriever": retriever_type,
                "effective_retriever": "test_stub",
                "dense_backend": "test_stub",
            },
        )


@dataclass
class NeverCalledICDQueryGateway:
    calls: int = 0

    async def structured(self, prompt: str, output_schema: type[Any]) -> Any:
        self.calls += 1
        raise AssertionError("HITL tests must not call the ICD query-fallback LLM")


@dataclass
class IsolatedHITLRuntime:
    retriever: IsolatedICDRetriever = field(default_factory=IsolatedICDRetriever)
    query_gateway: NeverCalledICDQueryGateway = field(default_factory=NeverCalledICDQueryGateway)

    def build_graph(self, *, llm_gateway: Any, language_validator: Any) -> Any:
        return build_clinical_note_graph(
            llm_gateway=llm_gateway,
            soap_composer=SOAPComposer(),
            language_validator=language_validator,
            icd_retriever=self.retriever,
            icd_query_gateway=self.query_gateway,
            enable_llm_query_fallback=False,
            review_mode="interactive",
            checkpointer=create_hitl_checkpointer(),
        )

    def assert_isolated_retrieval(self, result: dict[str, Any]) -> None:
        metadata = result["icd_retrieval_metadata"]
        assert self.retriever.calls == 1
        assert self.query_gateway.calls == 0
        assert result["icd_retrieval_status"] == "abstained"
        assert metadata.effective_retriever == "test_stub"
        assert metadata.dense_backend == "test_stub"
        assert metadata.error is None
        assert metadata.llm_query_fallback_used is False
        assert result["errors"] == []

    def assert_no_icd_calls(self) -> None:
        assert self.retriever.calls == 0
        assert self.query_gateway.calls == 0


class ForbiddenProductionLLMGateway:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("HITL tests must not construct a production LLM gateway")


def _forbid_default_catalog(cls: type[Any], *args: Any, **kwargs: Any) -> None:
    raise AssertionError("HITL tests must not open the production ICD catalog")


def _forbid_production_retrieval(*args: Any, **kwargs: Any) -> None:
    raise AssertionError("HITL tests must not run the production ICD retriever")


@pytest.fixture
def isolated_hitl_runtime(monkeypatch: pytest.MonkeyPatch) -> IsolatedHITLRuntime:
    project_root = Path(__file__).resolve().parents[2]
    normalization_config = project_root / "config" / "transcript_normalization.yaml"
    assert normalization_config.is_file()

    monkeypatch.setattr(
        normalize_node,
        "get_settings",
        lambda: SimpleNamespace(transcript_normalization_config_path=str(normalization_config)),
    )
    monkeypatch.setattr(
        icd_node,
        "load_icd_retrieval_config",
        lambda: SimpleNamespace(
            query_fallback=SimpleNamespace(
                enabled=False,
                retries=0,
                timeout_seconds=1.0,
            )
        ),
    )
    monkeypatch.setattr(
        icd_node.ICDCatalogIndex,
        "ensure",
        classmethod(_forbid_default_catalog),
    )
    monkeypatch.setattr(icd_node, "retrieve_icd_suggestions", _forbid_production_retrieval)
    monkeypatch.setattr(icd_node, "LLMGateway", ForbiddenProductionLLMGateway)
    monkeypatch.setattr(workflow_graph, "LLMGateway", ForbiddenProductionLLMGateway)
    return IsolatedHITLRuntime()


@pytest.fixture
def serde_events() -> Iterator[list[SerdeEvent]]:
    events: list[SerdeEvent] = []
    unregister = register_serde_event_listener(events.append)
    try:
        yield events
    finally:
        unregister()
