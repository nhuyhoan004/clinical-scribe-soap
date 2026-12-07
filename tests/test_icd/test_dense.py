from types import SimpleNamespace

import numpy as np
import pytest

from src.icd.dense import (
    DenseBackendUnavailable,
    DenseEmbeddingCache,
    DeterministicDenseStub,
    OpenRouterEmbeddingModel,
    TransformerDenseRetriever,
    get_default_dense_retriever,
)
from src.icd.index import ICDCatalogIndex
from tests.test_icd.test_index import _record, _write_catalog


def _index(tmp_path):
    source = tmp_path / "catalog.jsonl"
    _write_catalog(source, [_record("A", "A00", "Alpha"), _record("B", "B00", "Beta")])
    return ICDCatalogIndex.ensure(source, tmp_path / "index.db")


def test_deterministic_dense_stub_is_explicit_and_reproducible(tmp_path):
    strategy = DeterministicDenseStub({"alpha": ["B", "A"]})

    first = strategy.retrieve(_index(tmp_path), "alpha", top_k=2)
    second = strategy.retrieve(_index(tmp_path), "alpha", top_k=2)

    assert [hit.record.code for hit in first] == ["B00", "A00"]
    assert [hit.record.code for hit in second] == ["B00", "A00"]
    assert first[0].score_kind == "dense"
    assert first[0].dense_rank == 1


def test_transformer_unavailability_is_explicit(tmp_path):
    def unavailable(_model_identifier):
        raise DenseBackendUnavailable("sentence-transformers is not installed")

    strategy = TransformerDenseRetriever(model_factory=unavailable)

    with pytest.raises(DenseBackendUnavailable, match="not installed"):
        strategy.retrieve(_index(tmp_path), "alpha", top_k=2)


def test_dense_cache_key_requires_source_model_and_embedding_schema():
    metadata = DenseEmbeddingCache.metadata(
        source_sha256="source-a",
        model_identifier="model-a",
        embedding_schema_version="e5-v1",
    )

    assert DenseEmbeddingCache.is_valid(metadata, "source-a", "model-a", "e5-v1")
    assert not DenseEmbeddingCache.is_valid(metadata, "source-b", "model-a", "e5-v1")
    assert not DenseEmbeddingCache.is_valid(metadata, "source-a", "model-b", "e5-v1")
    assert not DenseEmbeddingCache.is_valid(metadata, "source-a", "model-a", "e5-v2")


def test_multiview_dense_aggregates_to_one_hit_per_record(tmp_path):
    source = tmp_path / "catalog.jsonl"
    first = _record("A", "A00", "Alpha")
    first["additional_coding_guidance_vi"] = "Tên alpha liên quan"
    _write_catalog(source, [first, _record("B", "B00", "Beta")])
    index = ICDCatalogIndex.ensure(source, tmp_path / "index.db")

    class FakeModel:
        def encode(self, texts, **kwargs):
            vectors = []
            for text in texts:
                if len(texts) == 1 or "Alpha" in text or "alpha" in text:
                    vectors.append([1.0, 0.0])
                else:
                    vectors.append([0.0, 1.0])
            return np.asarray(vectors, dtype=np.float32)

    retriever = TransformerDenseRetriever(
        model_identifier="fake/model",
        model_factory=lambda _: FakeModel(),
        cache_path=tmp_path / "dense.npz",
        multi_view=True,
    )

    hits = retriever.retrieve(index, "alpha", top_k=10)
    prebuild_report = retriever.prebuild(index)

    assert [hit.record.code for hit in hits].count("A00") == 1
    assert hits[0].record.code == "A00"
    assert prebuild_report["view_count"] > index.record_count
    assert prebuild_report["dtype"] == "float32"
    with np.load(tmp_path / "dense.npz", allow_pickle=False) as cache:
        assert cache["embeddings"].dtype == np.float32
        assert cache["embeddings"].shape[0] > index.record_count


def test_default_dense_retriever_is_reused_within_the_process():
    get_default_dense_retriever.cache_clear()

    assert get_default_dense_retriever() is get_default_dense_retriever()


def test_single_view_profile_preserves_the_legacy_search_text(tmp_path):
    index = _index(tmp_path)

    class RecordingModel:
        def __init__(self):
            self.encoded_batches = []

        def encode(self, texts, **kwargs):
            self.encoded_batches.append(list(texts))
            return np.ones((len(texts), 2), dtype=np.float32)

    model = RecordingModel()
    retriever = TransformerDenseRetriever(
        model_identifier="fake/model",
        model_factory=lambda _: model,
        cache_path=tmp_path / "single.npz",
        multi_view=False,
    )

    retriever.retrieve(index, "alpha", top_k=1)

    passage_batch = model.encoded_batches[0]
    assert passage_batch == [record.search_text for record in index.records()]


def test_openrouter_embedding_adapter_batches_and_restores_response_order(caplog):
    class FakeEmbeddings:
        def __init__(self):
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            data = [
                SimpleNamespace(index=index, embedding=[float(index), 1.0])
                for index in reversed(range(len(kwargs["input"])))
            ]
            return SimpleNamespace(data=data, usage=SimpleNamespace(prompt_tokens=7))

    embeddings = FakeEmbeddings()
    model = OpenRouterEmbeddingModel(
        SimpleNamespace(embeddings=embeddings),
        "baai/bge-m3",
        {"data_collection": "deny", "allow_fallbacks": False},
    )

    with caplog.at_level("DEBUG", logger="src.icd.dense"):
        vectors = model.encode(["a", "b", "c"], batch_size=2, max_length=256)

    assert vectors == [[0.0, 1.0], [1.0, 1.0], [0.0, 1.0]]
    assert [call["model"] for call in embeddings.calls] == ["baai/bge-m3", "baai/bge-m3"]
    assert all(call["encoding_format"] == "float" for call in embeddings.calls)
    assert all(call["extra_body"]["provider"]["data_collection"] == "deny" for call in embeddings.calls)
    assert model.request_count == 2
    assert model.prompt_tokens == 14
    assert "Sending embedding batch 1/2" in caplog.text
    assert "Completed embedding batch 2/2" in caplog.text
    assert "progress 100.0%" in caplog.text


def test_provider_routing_change_invalidates_dense_cache(tmp_path):
    index = _index(tmp_path)
    cache_path = tmp_path / "routed.npz"

    class RecordingModel:
        def __init__(self):
            self.calls = []

        def encode(self, texts, **kwargs):
            self.calls.append(list(texts))
            return np.ones((len(texts), 2), dtype=np.float32)

    first_model = RecordingModel()
    first = TransformerDenseRetriever(
        model_factory=lambda _: first_model,
        cache_path=cache_path,
        multi_view=False,
        backend="openrouter",
        api_provider_order=["DeepInfra"],
    )
    first.retrieve(index, "alpha", top_k=1)

    second_model = RecordingModel()
    second = TransformerDenseRetriever(
        model_factory=lambda _: second_model,
        cache_path=cache_path,
        multi_view=False,
        backend="openrouter",
        api_provider_order=["Parasail"],
    )
    second.retrieve(index, "alpha", top_k=1)

    assert len(first_model.calls) == 2
    assert len(second_model.calls) == 2
