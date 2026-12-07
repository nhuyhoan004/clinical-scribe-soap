import asyncio
import threading

import pytest

from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.icd.dense import DeterministicDenseStub
from src.icd.index import ICDCatalogIndex
from src.icd.models import ICDRetrievalOutput
from src.transcript.models import SpeakerTurn, TranscriptNormalizationResult
from src.workflow.nodes.icd import (
    assess_icd_eligibility_node,
    finalize_icd_not_run_node,
    retrieve_icd_node,
)
from tests.test_icd.test_index import _record, _write_catalog


def _normalization() -> TranscriptNormalizationResult:
    return TranscriptNormalizationResult(
        original_text="doctor says acute bronchitis",
        normalized_text="doctor says acute bronchitis",
        turns=[
            SpeakerTurn(
                speaker="doctor",
                text="doctor says acute bronchitis",
                normalized_start=0,
                normalized_end=29,
                original_start=0,
                original_end=29,
            )
        ],
    )


def _fact(
    fact_id: str,
    concept: str,
    assessment_type: str,
    *,
    context: str | None = None,
) -> ClinicalFact:
    fact_text = context or concept
    return ClinicalFact(
        fact_id=fact_id,
        category="assessment",
        concept=concept,
        text=fact_text,
        assertion="present",
        temporality="current",
        assessment_type=assessment_type,
        evidence=[FactEvidence(turn_index=0, quote=concept, source_span=SourceSpan(start=0, end=len(concept)))],
    )


def _state(*facts: ClinicalFact) -> dict:
    return {
        "clinical_facts": ClinicalFactsOutput(facts=list(facts)),
        "normalization": _normalization(),
        "extraction_status": "success",
        "workflow_status": "ready_for_icd",
        "errors": [],
    }


def _index(tmp_path):
    source = tmp_path / "catalog.jsonl"
    _write_catalog(source, [_record("J209", "J20.9", "Acute bronchitis")])
    return ICDCatalogIndex.ensure(source, tmp_path / "index.db")


@pytest.mark.asyncio
async def test_eligibility_skip_finalizes_as_not_run_and_ready_for_review():
    state = _state(_fact("D1", "possible pneumonia", "differential"))

    eligibility_patch = await assess_icd_eligibility_node(state)
    state.update(eligibility_patch)
    result = await finalize_icd_not_run_node(state)

    assert eligibility_patch["icd_eligibility"].status == "not_codable"
    assert result["icd_retrieval_status"] == "not_run"
    assert result["workflow_status"] == "ready_for_review"
    assert result["icd_suggestions"] == []


@pytest.mark.asyncio
async def test_eligible_assessment_runs_retrieval_and_returns_canonical_suggestions(tmp_path):
    state = _state(_fact("A1", "Acute bronchitis", "confirmed_diagnosis"))

    eligibility_patch = await assess_icd_eligibility_node(state)
    state.update(eligibility_patch)
    result = await retrieve_icd_node(
        state,
        catalog=_index(tmp_path),
        dense_strategy=DeterministicDenseStub({"Acute bronchitis": ["J209"]}),
    )

    assert result["icd_retrieval_status"] == "matched"
    assert result["workflow_status"] == "ready_for_review"
    assert result["icd_suggestions"][0].code == "J20.9"


@pytest.mark.asyncio
async def test_eligible_retrieval_exception_is_failed_but_reviewable():
    class BrokenCatalog:
        @property
        def record_count(self):
            raise RuntimeError("index unavailable")

    state = _state(_fact("A1", "Acute bronchitis", "confirmed_diagnosis"))
    state.update(await assess_icd_eligibility_node(state))

    result = await retrieve_icd_node(state, catalog=BrokenCatalog())

    assert result["icd_retrieval_status"] == "failed"
    assert result["icd_suggestions"] == []
    assert result["icd_retrieval_metadata"].error
    assert result["workflow_status"] == "ready_for_review"


@pytest.mark.asyncio
async def test_sync_retriever_runs_outside_the_event_loop_thread():
    event_loop_thread = threading.get_ident()

    class ThreadRecordingRetriever:
        def __init__(self):
            self.thread_id = None

        def retrieve(self, *args, **kwargs):
            self.thread_id = threading.get_ident()
            return ICDRetrievalOutput(
                status="not_run",
                suggestions=[],
                metadata={
                    "requested_retriever": "stage_2_lexical_safety",
                    "effective_retriever": "not_run",
                    "dense_backend": "not_run",
                },
            )

    retriever = ThreadRecordingRetriever()
    state = _state(_fact("A1", "Acute bronchitis", "confirmed_diagnosis"))
    state.update(await assess_icd_eligibility_node(state))

    await retrieve_icd_node(state, retriever=retriever)
    await asyncio.sleep(0)

    assert retriever.thread_id is not None
    assert retriever.thread_id != event_loop_thread


class RecordingQueryGateway:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0
        self.prompts = []

    async def structured(self, prompt, output_schema):
        self.calls += 1
        self.prompts.append(prompt)
        return output_schema.model_validate(self.payload)


@pytest.mark.asyncio
async def test_query_fallback_reruns_with_only_grounded_modifier(tmp_path):
    source = tmp_path / "fallback-catalog.jsonl"
    _write_catalog(source, [_record("J209", "J20.9", "Viêm phế quản cấp")])
    index = ICDCatalogIndex.ensure(source, tmp_path / "fallback-index.db")
    state = _state(
        _fact(
            "A1",
            "viêm",
            "confirmed_diagnosis",
            context="Viêm phế quản cấp.",
        )
    )
    state.update(await assess_icd_eligibility_node(state))
    gateway = RecordingQueryGateway(
        {
            "assessments": [
                {
                    "assessment_fact_id": "A1",
                    "modifiers": [{"category": "anatomical_site", "quote": "phế quản"}],
                }
            ]
        }
    )

    result = await retrieve_icd_node(
        state,
        catalog=index,
        dense_strategy=DeterministicDenseStub({}),
        query_gateway=gateway,
    )

    assert gateway.calls == 1
    assert result["icd_retrieval_status"] == "matched"
    metadata = result["icd_retrieval_metadata"]
    assert metadata.llm_query_fallback_used is True
    assert metadata.query_strategy_by_assessment["A1"] == "llm_fallback"
    assert "phế quản" in metadata.query_components_by_assessment["A1"].rerank_text


@pytest.mark.asyncio
async def test_invalid_query_fallback_quote_preserves_deterministic_abstention(tmp_path):
    source = tmp_path / "invalid-fallback-catalog.jsonl"
    _write_catalog(source, [_record("J209", "J20.9", "Viêm phế quản cấp")])
    index = ICDCatalogIndex.ensure(source, tmp_path / "invalid-fallback-index.db")
    state = _state(_fact("A1", "viêm", "confirmed_diagnosis", context="Viêm phế quản cấp."))
    state.update(await assess_icd_eligibility_node(state))
    gateway = RecordingQueryGateway(
        {
            "assessments": [
                {
                    "assessment_fact_id": "A1",
                    "modifiers": [{"category": "complication", "quote": "áp xe"}],
                }
            ]
        }
    )

    result = await retrieve_icd_node(
        state,
        catalog=index,
        dense_strategy=DeterministicDenseStub({}),
        query_gateway=gateway,
    )

    assert gateway.calls == 1
    assert result["icd_retrieval_status"] == "abstained"
    assert result["icd_retrieval_metadata"].llm_query_fallback_used is True


@pytest.mark.asyncio
async def test_query_fallback_batches_all_abstained_assessments_into_one_call(tmp_path):
    source = tmp_path / "batched-fallback-catalog.jsonl"
    _write_catalog(
        source,
        [
            _record("J209", "J20.9", "Viêm phế quản cấp"),
            _record("J189", "J18.9", "Viêm phổi"),
        ],
    )
    state = _state(
        _fact("A1", "viêm", "confirmed_diagnosis", context="Viêm phế quản cấp."),
        _fact("A2", "viêm", "confirmed_diagnosis", context="Viêm phổi cộng đồng."),
    )
    state.update(await assess_icd_eligibility_node(state))
    gateway = RecordingQueryGateway({"assessments": []})

    await retrieve_icd_node(
        state,
        catalog=ICDCatalogIndex.ensure(source, tmp_path / "batched-fallback-index.db"),
        dense_strategy=DeterministicDenseStub({}),
        query_gateway=gateway,
    )

    assert gateway.calls == 1
    assert '"assessment_fact_id": "A1"' in gateway.prompts[0]
    assert '"assessment_fact_id": "A2"' in gateway.prompts[0]


@pytest.mark.asyncio
async def test_matched_query_does_not_call_query_fallback(tmp_path):
    gateway = RecordingQueryGateway({"assessments": []})
    state = _state(_fact("A1", "Acute bronchitis", "confirmed_diagnosis"))
    state.update(await assess_icd_eligibility_node(state))

    result = await retrieve_icd_node(
        state,
        catalog=_index(tmp_path),
        dense_strategy=DeterministicDenseStub({"Acute bronchitis": ["J209"]}),
        query_gateway=gateway,
    )

    assert result["icd_retrieval_status"] == "matched"
    assert gateway.calls == 0


@pytest.mark.asyncio
async def test_safety_abstention_does_not_call_query_fallback(tmp_path):
    source = tmp_path / "safety-catalog.jsonl"
    _write_catalog(
        source,
        [
            _record(
                "J20",
                "J20",
                "Viêm phế quản",
                record_type="three_character_group",
                requires_more_specific_code=True,
            )
        ],
    )
    gateway = RecordingQueryGateway({"assessments": []})
    state = _state(
        _fact(
            "A1",
            "viêm phế quản",
            "confirmed_diagnosis",
            context="Viêm phế quản cấp.",
        )
    )
    state.update(await assess_icd_eligibility_node(state))

    result = await retrieve_icd_node(
        state,
        catalog=ICDCatalogIndex.ensure(source, tmp_path / "safety-index.db"),
        dense_strategy=DeterministicDenseStub({}),
        query_gateway=gateway,
    )

    assert result["icd_retrieval_status"] == "abstained"
    assert result["icd_retrieval_metadata"].abstention_reason == "requires_more_specific_code"
    assert gateway.calls == 0


@pytest.mark.asyncio
async def test_query_fallback_timeout_preserves_reviewable_deterministic_result(tmp_path):
    class TimeoutGateway:
        async def structured(self, prompt, output_schema):
            raise TimeoutError("query fallback timeout")

    source = tmp_path / "timeout-catalog.jsonl"
    _write_catalog(source, [_record("J209", "J20.9", "Viêm phế quản cấp")])
    state = _state(_fact("A1", "viêm", "confirmed_diagnosis", context="Viêm phế quản cấp."))
    state.update(await assess_icd_eligibility_node(state))

    result = await retrieve_icd_node(
        state,
        catalog=ICDCatalogIndex.ensure(source, tmp_path / "timeout-index.db"),
        dense_strategy=DeterministicDenseStub({}),
        query_gateway=TimeoutGateway(),
    )

    assert result["icd_retrieval_status"] == "abstained"
    metadata = result["icd_retrieval_metadata"]
    assert metadata.llm_query_fallback_used is True
    assert metadata.llm_query_fallback_error == "TimeoutError"
