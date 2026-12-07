from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Integer

import src.icd.postgres_dense as postgres_dense
from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.icd.dense import DenseBackendUnavailable, DeterministicDenseStub
from src.icd.index import ICDCatalogIndex
from src.icd.lexical import LexicalRetriever
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult
from src.icd.postgres_dense import (
    Icd10IndexBuildInProgressError,
    Icd10PgVectorIndexer,
    PgVectorDenseRetriever,
    derive_persistent_views,
    embedding_fingerprint,
    normalize_exact_term,
)
from src.icd.retrieval import STAGE_4_HYBRID_RRF, retrieve_icd_suggestions
from tests.test_icd.test_index import _record, _write_catalog


class _UnavailableDense:
    backend_name = "pgvector"

    def retrieve(self, index, query, top_k):
        raise DenseBackendUnavailable("no active embedding set")


def _output(index: ICDCatalogIndex, concept: str, dense=None):
    fact = ClinicalFact(
        fact_id="assessment-1",
        category="assessment",
        concept=concept,
        text=concept,
        assertion="present",
        temporality="current",
        assessment_type="confirmed_diagnosis",
        evidence=[FactEvidence(turn_index=0, quote=concept, source_span=SourceSpan(start=0, end=len(concept)))],
    )
    return retrieve_icd_suggestions(
        ICDEligibilityOutput(
            status="eligible",
            assessments=[
                ICDEligibilityResult(
                    status="eligible",
                    assessment_fact_id=fact.fact_id,
                    assessment_type="confirmed_diagnosis",
                    query_concept=concept,
                    reason="confirmed",
                )
            ],
        ),
        ClinicalFactsOutput(facts=[fact]),
        index,
        dense_strategy=dense or _UnavailableDense(),
        retriever_type=STAGE_4_HYBRID_RRF,
    )


def _index(tmp_path, records):
    source = tmp_path / "catalog.jsonl"
    _write_catalog(source, records)
    return ICDCatalogIndex.ensure(source, tmp_path / "index.db")


def test_exact_normalization_keeps_vietnamese_diacritics():
    assert normalize_exact_term("  Nhồi-máu CƠ TIM! ") == "nhồi máu cơ tim"
    assert normalize_exact_term("nhồi máu cơ tim") != normalize_exact_term("nhoi mau co tim")


def test_dense_failure_allows_only_unique_trusted_exact(tmp_path):
    index = _index(tmp_path, [_record("A", "I21", "Nhồi máu cơ tim")])

    output = _output(index, "Nhồi máu cơ tim")

    assert output.status == "degraded"
    assert output.metadata.retrieval_mode == "trusted_lexical_exact"
    assert output.suggestions[0].reliability == "trusted_exact"
    assert output.suggestions[0].requires_manual_confirmation is True


def test_ambiguous_curated_alias_abstains(tmp_path):
    first = _record("A", "A00", "Bệnh A")
    second = _record("B", "B00", "Bệnh B")
    first["aliases_vi"] = ["tên chung"]
    second["aliases_vi"] = ["tên chung"]
    index = _index(tmp_path, [first, second])

    output = _output(index, "tên chung")

    assert output.status == "unavailable"
    assert output.metadata.retrieval_mode == "none"
    assert output.suggestions == []


def test_fuzzy_lexical_is_review_only(tmp_path):
    index = _index(tmp_path, [_record("A", "A00", "Alpha syndrome")])

    output = _output(index, "Alpha")

    assert output.status == "degraded"
    assert output.metadata.retrieval_mode == "lexical_only"
    assert output.suggestions[0].reliability == "review_only"
    assert output.suggestions[0].retrieval_mode == "lexical_only"


def test_fingerprint_and_view_keys_are_deterministic(tmp_path):
    record = _record("A", "A00", "Alpha")
    record["aliases_vi"] = ["Tên A", "Tên Alpha"]
    index = _index(tmp_path, [record])

    first_views = derive_persistent_views(index)
    second_views = derive_persistent_views(index)
    first_fingerprint = embedding_fingerprint(index, provider="openrouter", model="baai/bge-m3", dimension=1024)

    assert [view.view_key for view in first_views] == [view.view_key for view in second_views]
    assert len({view.view_key for view in first_views}) == len(first_views)
    assert first_fingerprint == embedding_fingerprint(index, provider="openrouter", model="baai/bge-m3", dimension=1024)


def test_semantic_synonym_can_be_found_by_dense_when_lexical_misses(tmp_path):
    index = _index(tmp_path, [_record("A", "I21", "Acute myocardial infarction")])

    assert LexicalRetriever(index).retrieve("heart attack") == []
    output = _output(index, "heart attack", DeterministicDenseStub({"heart attack": ["A"]}))

    assert output.status == "matched"
    assert output.suggestions[0].code == "I21"
    assert output.metadata.retrieval_mode == "hybrid"


def test_pgvector_query_binds_vector_as_typed_list(monkeypatch):
    captured = {}

    class FakeSession:
        def __init__(self, active=None):
            self.active = active

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def begin(self):
            return nullcontext()

        def scalar(self, _statement):
            return self.active

        def execute(self, statement, parameters):
            if "query_vector" in parameters:
                captured["statement"] = statement
                captured["parameters"] = parameters
            if "timeout_ms" in parameters:
                captured["timeout_statement"] = statement
                captured["timeout_parameters"] = parameters
            return SimpleNamespace(all=lambda: [])

    sessions = iter([FakeSession(SimpleNamespace(id="active-set")), FakeSession()])
    retriever = PgVectorDenseRetriever.__new__(PgVectorDenseRetriever)
    retriever.session_factory = lambda: next(sessions)
    retriever.embedding_provider = "openrouter"
    retriever.model_identifier = "test-model"
    retriever.embedding_dimension = 3
    retriever.statement_timeout_ms = 1000
    retriever._encoder_owner = SimpleNamespace(_load_model=lambda: object())
    monkeypatch.setattr(postgres_dense, "embedding_fingerprint", lambda *_args, **_kwargs: "fp")
    monkeypatch.setattr(
        postgres_dense,
        "_encode_model",
        lambda *_args, **_kwargs: [[3.0, 4.0, 0.0]],
    )

    assert retriever.retrieve(object(), "query", 1) == []

    parameter = captured["statement"]._bindparams["query_vector"]

    assert isinstance(parameter.type, VECTOR)
    assert parameter.type.dim == 3
    assert captured["parameters"]["query_vector"] == pytest.approx([0.6, 0.8, 0.0])
    timeout_parameter = captured["timeout_statement"]._bindparams["timeout_ms"]
    assert isinstance(timeout_parameter.type, Integer)
    assert captured["timeout_parameters"] == {"timeout_ms": 1000}


@pytest.mark.parametrize("value", [True, 99, 30_001, "1000", "0; RESET ALL"])
def test_statement_timeout_has_defense_in_depth_validation(value):
    with pytest.raises(ValueError, match="statement_timeout_ms"):
        PgVectorDenseRetriever._validated_statement_timeout_ms(value)


def test_indexer_reuses_nonblocking_advisory_lock_connection(monkeypatch):
    class FakeConnection:
        def __init__(self, *, acquired=True):
            self.acquired = acquired
            self.statements = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, statement, _parameters):
            self.statements.append(str(statement))

        def scalar(self, statement, _parameters):
            self.statements.append(str(statement))
            return self.acquired

        def commit(self):
            return None

    class FakeSessionContext:
        def __init__(self):
            self.session = object()

        def __enter__(self):
            return self.session

        def __exit__(self, *_args):
            return None

    connection = FakeConnection()
    indexer = Icd10PgVectorIndexer(
        engine=SimpleNamespace(connect=lambda: connection),
    )
    monkeypatch.setattr(
        postgres_dense,
        "load_icd_retrieval_config",
        lambda: SimpleNamespace(
            dense=SimpleNamespace(
                embedding_dimension=postgres_dense.EMBEDDING_DIMENSION,
                backend="openrouter",
                model_identifier="test-model",
            )
        ),
    )
    monkeypatch.setattr(postgres_dense, "embedding_fingerprint", lambda *_args, **_kwargs: "0" * 64)
    monkeypatch.setattr(postgres_dense, "derive_persistent_views", lambda _index: [])
    sessions = []

    class BoundSession(FakeSessionContext):
        def __init__(self, *, bind, autoflush):
            super().__init__()
            sessions.append({"bind": bind, "autoflush": autoflush, "session": self.session})

    monkeypatch.setattr(postgres_dense, "Session", BoundSession)
    monkeypatch.setattr(
        indexer,
        "_run_locked",
        lambda _index, _views, _fingerprint, session: {"session": session},
    )

    report = indexer.run(object())

    assert sessions[0]["bind"] is connection
    assert sessions[0]["autoflush"] is False
    assert report["session"] is sessions[0]["session"]
    assert connection.statements == [
        "SELECT pg_try_advisory_lock(:key)",
        "SELECT pg_advisory_unlock(:key)",
    ]


def test_indexer_fails_fast_if_advisory_lock_is_busy(monkeypatch):
    class BusyConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def scalar(self, _statement, _parameters):
            return False

        def commit(self):
            return None

    indexer = Icd10PgVectorIndexer(
        engine=SimpleNamespace(connect=BusyConnection),
    )
    monkeypatch.setattr(
        postgres_dense,
        "load_icd_retrieval_config",
        lambda: SimpleNamespace(
            dense=SimpleNamespace(
                embedding_dimension=postgres_dense.EMBEDDING_DIMENSION,
                backend="openrouter",
                model_identifier="test-model",
            )
        ),
    )
    monkeypatch.setattr(postgres_dense, "embedding_fingerprint", lambda *_args, **_kwargs: "0" * 64)
    monkeypatch.setattr(postgres_dense, "derive_persistent_views", lambda _index: [])

    with pytest.raises(Icd10IndexBuildInProgressError, match="already in progress"):
        indexer.run(object())


def test_activate_serializes_state_transition_before_writes():
    events = []

    class FakeQuery:
        def filter(self, *_args):
            return self

        def update(self, *_args, **_kwargs):
            events.append("deactivate")

    class FakeSession:
        def execute(self, statement):
            events.append(str(statement))

        def query(self, _model):
            return FakeQuery()

    target = SimpleNamespace(id="target", status="building", active=False)

    Icd10PgVectorIndexer._activate(FakeSession(), target)

    assert events == [
        "LOCK TABLE icd10_embedding_sets IN SHARE ROW EXCLUSIVE MODE",
        "deactivate",
    ]
    assert target.status == "ready"
    assert target.active is True
