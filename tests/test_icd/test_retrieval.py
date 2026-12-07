from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.icd.dense import DenseBackendUnavailable, DeterministicDenseStub
from src.icd.index import ICDCatalogIndex
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult, RetrievalHit
from src.icd.retrieval import (
    STAGE_4_HYBRID_RRF,
    STAGE_5_HYBRID_RERANK,
    fuse_ranked_hits,
    retrieve_icd_suggestions,
)
from tests.test_icd.test_index import _record, _write_catalog


def _index(tmp_path):
    source = tmp_path / "catalog.jsonl"
    _write_catalog(
        source,
        [
            _record("A", "A00", "Alpha"),
            _record("B", "B00", "Beta"),
            _record("C", "C00", "Gamma"),
            _record("D", "D00", "Delta"),
        ],
    )
    return ICDCatalogIndex.ensure(source, tmp_path / "index.db")


def _hit(index, record_id, *, kind, rank):
    return RetrievalHit(
        record=index.get(record_id),
        retrieval_score=1.0 / rank,
        score_kind=kind,
        matched_step=kind,
        lexical_rank=rank if kind == "lexical" else None,
        dense_rank=rank if kind == "dense" else None,
        dense_score=1.0 / rank if kind == "dense" else None,
    )


def _fact(fact_id, concept, *, assessment_type="confirmed_diagnosis"):
    return ClinicalFact(
        fact_id=fact_id,
        category="assessment",
        concept=concept,
        text=concept,
        assertion="present",
        temporality="current",
        assessment_type=assessment_type,
        evidence=[FactEvidence(turn_index=0, quote=concept, source_span=SourceSpan(start=0, end=len(concept)))],
    )


def test_rrf_merges_duplicate_records_and_preserves_branch_provenance(tmp_path):
    index = _index(tmp_path)
    fused = fuse_ranked_hits(
        [_hit(index, "A", kind="lexical", rank=1), _hit(index, "B", kind="lexical", rank=2)],
        [_hit(index, "B", kind="dense", rank=1), _hit(index, "D", kind="dense", rank=2)],
        rrf_k=10,
        top_k=4,
    )

    assert [hit.record.record_id for hit in fused] == ["B", "A", "D"]
    assert fused[0].score_kind == "rrf"
    assert fused[0].lexical_rank == 2
    assert fused[0].dense_rank == 1
    assert fused[0].fused_rrf_score == fused[0].retrieval_score


def test_retrieval_is_scoped_per_assessment_without_global_deduplication(tmp_path):
    index = _index(tmp_path)
    facts = ClinicalFactsOutput(facts=[_fact("assessment-a", "Alpha"), _fact("assessment-b", "Beta")])
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="assessment-a",
                assessment_type="confirmed_diagnosis",
                query_concept="Alpha",
                reason="confirmed diagnosis",
            ),
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="assessment-b",
                assessment_type="confirmed_diagnosis",
                query_concept="Beta",
                reason="confirmed diagnosis",
            ),
        ],
    )

    output = retrieve_icd_suggestions(
        eligibility,
        facts,
        index,
        dense_strategy=DeterministicDenseStub({"Alpha": ["A"], "Beta": ["A"]}),
        retriever_type=STAGE_4_HYBRID_RRF,
        final_top_k=1,
        retrieval_top_k=3,
    )

    assert output.status == "matched"
    assert [(item.assessment_fact_id, item.code) for item in output.suggestions] == [
        ("assessment-a", "A00"),
        ("assessment-b", "A00"),
    ]
    assert [item.rank for item in output.suggestions] == [1, 1]


def test_undifferentiated_assessment_can_retrieve_only_provisional_suggestions(tmp_path):
    index = _index(tmp_path)
    facts = ClinicalFactsOutput(facts=[_fact("assessment-a", "Alpha", assessment_type="undifferentiated")])
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="assessment-a",
                assessment_type="undifferentiated",
                query_concept="Alpha",
                warning="Requires confirmation.",
                reason="Provisional lookup.",
            )
        ],
    )

    output = retrieve_icd_suggestions(
        eligibility,
        facts,
        index,
        dense_strategy=DeterministicDenseStub({"Alpha": ["A"]}),
        retriever_type=STAGE_4_HYBRID_RRF,
        final_top_k=1,
        retrieval_top_k=3,
    )

    assert output.status == "matched"
    assert output.suggestions[0].code == "A00"
    assert output.suggestions[0].provisional is True
    assert output.suggestions[0].requires_manual_confirmation is True


def test_transformer_failure_uses_explicit_lexical_degraded_metadata(tmp_path):
    index = _index(tmp_path)
    facts = ClinicalFactsOutput(facts=[_fact("assessment-a", "Alpha")])
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="assessment-a",
                assessment_type="confirmed_diagnosis",
                query_concept="Alpha",
                reason="confirmed diagnosis",
            )
        ],
    )

    class UnavailableStrategy:
        backend_name = "transformer"

        def retrieve(self, index, query, top_k):
            raise DenseBackendUnavailable("transformer dependency unavailable")

    output = retrieve_icd_suggestions(
        eligibility,
        facts,
        index,
        dense_strategy=UnavailableStrategy(),
        retriever_type=STAGE_4_HYBRID_RRF,
    )

    assert output.status == "degraded"
    assert output.metadata.requested_retriever == "stage_4_hybrid_rrf"
    assert output.metadata.effective_retriever == "lexical_safety_fallback"
    assert output.metadata.dense_backend == "unavailable"
    assert output.suggestions[0].score_kind == "lexical"


def test_retrieval_uses_resolved_fact_concept_not_eligibility_or_soap_text(tmp_path):
    index = _index(tmp_path)
    facts = ClinicalFactsOutput(facts=[_fact("assessment-a", "Alpha")])
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="assessment-a",
                assessment_type="confirmed_diagnosis",
                query_concept="SOAP assessment paragraph with symptoms",
                reason="confirmed diagnosis",
            )
        ],
    )

    output = retrieve_icd_suggestions(
        eligibility,
        facts,
        index,
        dense_strategy=DeterministicDenseStub({"Alpha": ["A"]}),
        final_top_k=1,
        retrieval_top_k=3,
    )

    assert output.status == "matched"
    assert output.suggestions[0].code == "A00"


def test_stage_5_normalizes_query_reranks_and_exposes_candidate_trace(tmp_path):
    source = tmp_path / "catalog-stage5.jsonl"
    _write_catalog(
        source,
        [
            _record("J219", "J21.9", "Viêm tiểu phế quản cấp tính, không xác định"),
            _record("J209", "J20.9", "Viêm phế quản cấp tính, không xác định"),
        ],
    )
    index = ICDCatalogIndex.ensure(source, tmp_path / "index-stage5.db")
    facts = ClinicalFactsOutput(facts=[_fact("assessment-a", "Hiện tại là viêm phế quản cấp")])
    eligibility = ICDEligibilityOutput(
        status="eligible",
        assessments=[
            ICDEligibilityResult(
                status="eligible",
                assessment_fact_id="assessment-a",
                assessment_type="confirmed_diagnosis",
                query_concept="ignored",
                reason="confirmed diagnosis",
            )
        ],
    )

    output = retrieve_icd_suggestions(
        eligibility,
        facts,
        index,
        dense_strategy=DeterministicDenseStub({"viêm phế quản cấp": ["J219", "J209"]}),
        retriever_type=STAGE_5_HYBRID_RERANK,
        final_top_k=1,
        retrieval_top_k=5,
    )

    assert output.suggestions[0].code == "J20.9"
    assert output.suggestions[0].score_kind == "reranked"
    assert output.metadata.normalized_queries["assessment-a"] == "viêm phế quản cấp"
    assert output.metadata.query_strategy_by_assessment["assessment-a"] == "concept_only"
    assert output.metadata.retrieved_codes_by_assessment["assessment-a"]
