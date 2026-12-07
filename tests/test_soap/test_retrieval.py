import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import src.soap.retrieval as retrieval_module
from src.extraction.models import ClinicalFact, FactEvidence, SourceSpan
from src.icd.dense import DenseBackendUnavailable
from src.soap.models import SOAPRenderContext
from src.soap.retrieval import (
    DynamicSOAPRetriever,
    OpenRouterBGEEncoder,
    build_grounded_retrieval_query,
)
from src.soap.template import SOAPFewShotError, SOAPFewShotRegistry


class FakeRegistry:
    def __init__(self, templates):
        self.templates = templates

    def load_all(self):
        return self.templates


class KeywordEncoder:
    def encode(self, texts):
        return [self._vector(text) for text in texts]

    @staticmethod
    def _vector(text):
        lowered = text.casefold()
        if "đau ngực" in lowered or "tim mạch" in lowered:
            return [1.0, 0.0]
        return [0.0, 1.0]


class OrthogonalEncoder:
    def encode(self, texts):
        if len(texts) == 1:
            return [[1.0, 0.0]]
        return [[0.0, 1.0] for _ in texts]


class FailingEncoder:
    def encode(self, texts):
        raise RuntimeError("model is not cached")


class CountingKeywordEncoder(KeywordEncoder):
    def __init__(self):
        self.batch_sizes = []

    def encode(self, texts):
        self.batch_sizes.append(len(texts))
        return super().encode(texts)


class FakeOpenRouterEmbeddings:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        data = [
            SimpleNamespace(index=index, embedding=[float(index + 1), 1.0]) for index, _ in enumerate(kwargs["input"])
        ]
        return SimpleNamespace(data=data, usage=SimpleNamespace(prompt_tokens=4))


def _template(template_id, use_when):
    example = SimpleNamespace(
        example_id=f"{template_id}_example",
        input="Bệnh nhân mô tả triệu chứng đã ghi nhận.",
        output={
            "subjective": "Dữ kiện chủ quan.",
            "objective": "Dữ kiện khách quan.",
            "assessment": "Đánh giá.",
            "plan": "Kế hoạch.",
        },
    )
    return SimpleNamespace(
        template_id=template_id,
        display_name=template_id.replace("_", " "),
        version="1.0.0",
        use_when=use_when,
        few_shot_examples=[example],
    )


@pytest.fixture
def templates():
    return {
        "general_internal_medicine": _template(
            "general_internal_medicine",
            "Khám ngoại trú người lớn với vấn đề nội khoa chung.",
        ),
        "cardiology": _template(
            "cardiology",
            "Đau ngực, hồi hộp hoặc theo dõi bệnh tim mạch.",
        ),
        "pediatrics": _template(
            "pediatrics",
            "Bệnh nhân dưới 18 tuổi hoặc khám trẻ em.",
        ),
    }


def _fact(
    text="Bệnh nhân đau ngực khi gắng sức",
    *,
    category="symptom",
    fact_id="fact-secret-id",
    evidence_quote="Tên người bệnh Nguyễn Văn A",
):
    assessment_type = "working_diagnosis" if category == "assessment" else None
    return ClinicalFact(
        fact_id=fact_id,
        category=category,
        concept="đau ngực",
        text=text,
        assertion="present",
        temporality="current",
        assessment_type=assessment_type,
        evidence=[
            FactEvidence(
                turn_index=0,
                quote=evidence_quote,
                source_span=SourceSpan(start=0, end=5),
            )
        ],
    )


def _write_example(
    directory: Path,
    case_id: str,
    *,
    transcript="Bệnh nhân đau ngực khi đi bộ.",
    split="train",
    soap_text="Đau ngực.",
):
    directory.mkdir(parents=True, exist_ok=True)
    example_id = "aci_" + "".join(character if character.isalnum() else "_" for character in case_id.casefold())
    payload = {
        "example_id": example_id,
        "input": transcript,
        "output": {
            "subjective": soap_text,
            "objective": "Khám đã ghi nhận.",
            "assessment": "Đánh giá đã ghi nhận.",
            "plan": "Kế hoạch đã ghi nhận.",
        },
        "metadata": {
            "source": "aci_benchmark",
            "source_case_id": case_id,
            "source_split": split,
            "source_license": "CC-BY-4.0",
            "source_sha256": "0" * 64,
        },
    }
    (directory / f"{case_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def _retriever(templates, train_directory, **kwargs):
    return DynamicSOAPRetriever(
        template_registry=FakeRegistry(templates),
        few_shot_directory=train_directory,
        **kwargs,
    )


def test_grounded_query_excludes_other_facts_ids_evidence_and_raw_context():
    query = build_grounded_retrieval_query(
        [
            _fact(),
            _fact(
                text="Số hồ sơ MRN-123 và tên đầy đủ",
                category="other",
                fact_id="other-secret-id",
            ),
        ],
        SOAPRenderContext(
            age_bucket="adult",
            gender="female",
            encounter_type="Khám ngoại trú lần đầu patient-secret-987",
            exclude_case_id="excluded-secret-case",
        ),
    )

    assert "đau ngực" in query
    assert "age_bucket adult" in query
    assert "gender female" in query
    assert "encounter_type outpatient" in query
    assert "patient-secret" not in query
    assert "MRN-123" not in query
    assert "fact-secret-id" not in query
    assert "Nguyễn Văn A" not in query
    assert "excluded-secret-case" not in query


def test_hybrid_selects_specialty_and_one_synthetic_plus_one_aci_example(tmp_path, templates):
    train = tmp_path / "train"
    _write_example(train, "aci-heart")
    retriever = _retriever(
        templates,
        train,
        dense_encoder=KeywordEncoder(),
    )

    result = retriever.retrieve(
        [_fact()],
        SOAPRenderContext(age_bucket="adult", gender="female", encounter_type="outpatient"),
    )

    assert result.template.template_id == "cardiology"
    assert result.metadata.selection_reason == "specialty_threshold_and_margin"
    assert result.metadata.retrieval_mode == "hybrid"
    cardiology_score = result.metadata.template_scores["cardiology"]
    assert cardiology_score.dense == pytest.approx(1.0)
    assert cardiology_score.combined == pytest.approx(0.7 + 0.3 * cardiology_score.lexical)
    assert result.selected_example_ids == (
        "synthetic:cardiology_example",
        "aci:aci-heart",
    )
    assert len(result.examples) == 2
    assert len(result.few_shot_text) <= 24_000


def test_patient_under_18_forces_pediatrics(tmp_path, templates):
    train = tmp_path / "train"
    train.mkdir()
    result = _retriever(
        templates,
        train,
        enable_dense=False,
    ).retrieve(
        [_fact()],
        SOAPRenderContext(age_bucket="pediatric", gender="male"),
    )

    assert result.template.template_id == "pediatrics"
    assert result.metadata.selection_reason == "pediatrics_age_priority"
    assert result.selected_example_ids == ("synthetic:pediatrics_example",)


def test_low_specialty_score_uses_general_fallback(tmp_path, templates):
    train = tmp_path / "train"
    train.mkdir()
    fact = _fact(text="Triệu chứng hoàn toàn không có từ chung", evidence_quote="trích dẫn")
    fact = fact.model_copy(update={"concept": "không rõ"})

    result = _retriever(
        templates,
        train,
        dense_encoder=OrthogonalEncoder(),
    ).retrieve([fact])

    assert result.template.template_id == "general_internal_medicine"
    assert result.metadata.selection_reason == "general_threshold_or_margin_fallback"


def test_empty_grounded_query_uses_general_without_calling_dense(tmp_path, templates):
    train = tmp_path / "train"
    train.mkdir()

    result = _retriever(
        templates,
        train,
        dense_encoder=FailingEncoder(),
    ).retrieve([])

    assert result.template.template_id == "general_internal_medicine"
    assert result.metadata.template_retrieval_mode == "not_available"
    assert result.metadata.warnings == ()


def test_dense_failure_cleanly_falls_back_to_lexical(tmp_path, templates):
    train = tmp_path / "train"
    train.mkdir()

    relevant_fact = _fact(text="Đau ngực, hồi hộp, theo dõi bệnh tim mạch.")
    result = _retriever(
        templates,
        train,
        dense_encoder=FailingEncoder(),
    ).retrieve([relevant_fact])

    assert result.template.template_id == "cardiology"
    assert result.metadata.retrieval_mode == "lexical_fallback"
    assert result.metadata.template_retrieval_mode == "lexical_fallback"
    assert result.metadata.template_scores["cardiology"].dense is None
    assert any("RuntimeError" in warning for warning in result.metadata.warnings)


def test_generic_lexical_overlap_does_not_force_a_specialty(tmp_path, templates):
    train = tmp_path / "train"
    train.mkdir()
    generic_fact = _fact(text="Bệnh nhân đến khám bệnh.").model_copy(update={"concept": "bệnh"})

    result = _retriever(
        templates,
        train,
        enable_dense=False,
    ).retrieve([generic_fact])

    assert result.template.template_id == "general_internal_medicine"
    assert result.metadata.template_scores["cardiology"].combined < 0.45


def test_catalog_reads_only_direct_json_children(tmp_path):
    train = tmp_path / "fewshots"
    _write_example(train, "direct-train", split="valid")
    _write_example(train / "nested", "nested-test", split="clinicalnlp_taskB_test1")
    _write_example(train.parent / "test", "sibling-test", split="clinicalnlp_taskC_test2")

    examples = SOAPFewShotRegistry(train).load_all()

    assert list(examples) == ["aci_direct_train"]
    assert examples["aci_direct_train"].metadata.source_case_id == "direct-train"


def test_catalog_rejects_test_split(tmp_path):
    train = tmp_path / "train"
    _write_example(train, "leaked-test", split="clef_taskC_test3")

    with pytest.raises(SOAPFewShotError, match="source_split"):
        SOAPFewShotRegistry(train).load_all()


def test_catalog_rejects_empty_output_section(tmp_path):
    train = tmp_path / "train"
    _write_example(train, "empty-soap-section", soap_text="")

    with pytest.raises(SOAPFewShotError, match="cannot be empty"):
        SOAPFewShotRegistry(train).load_all()


def test_exclude_case_id_prevents_self_retrieval(tmp_path, templates):
    train = tmp_path / "train"
    _write_example(train, "same-case")
    result = _retriever(
        templates,
        train,
        enable_dense=False,
    ).retrieve(
        [_fact()],
        SOAPRenderContext(exclude_case_id="same-case"),
    )

    assert "aci:same-case" not in result.selected_example_ids
    assert result.metadata.benchmark_scores == {}


def test_retrieval_skips_nearest_oversized_example_without_cutting_it(tmp_path, templates):
    train = tmp_path / "train"
    _write_example(
        train,
        "a-too-large",
        transcript="đau ngực tim mạch " * 500,
        soap_text="đau ngực tim mạch " * 500,
    )
    _write_example(
        train,
        "b-fits",
        transcript="Bệnh nhân đau ngực.",
        soap_text="Đau ngực.",
    )
    retriever = _retriever(
        templates,
        train,
        enable_dense=False,
        max_examples_chars=1_000,
    )

    result = retriever.retrieve([_fact(text="Đau ngực, hồi hộp, theo dõi bệnh tim mạch.")])

    assert result.selected_example_ids == (
        "synthetic:cardiology_example",
        "aci:b-fits",
    )
    assert "a-too-large" not in result.few_shot_text
    assert len(result.few_shot_text) <= 1_000


def test_retrieval_metadata_is_json_ready(tmp_path, templates):
    train = tmp_path / "train"
    train.mkdir()
    result = _retriever(templates, train, enable_dense=False).retrieve(
        [_fact(text="Đau ngực, hồi hộp, theo dõi bệnh tim mạch.")]
    )

    metadata = result.metadata.as_dict()

    assert metadata["template_id"] == "cardiology"
    assert metadata["selected_example_ids"] == ["synthetic:cardiology_example"]
    json.dumps(metadata)


def test_dense_document_embeddings_are_cached_across_requests(tmp_path, templates):
    train = tmp_path / "train"
    _write_example(train, "cached-heart")
    _write_example(train, "cached-heart-second")
    encoder = CountingKeywordEncoder()
    retriever = _retriever(templates, train, dense_encoder=encoder)

    retriever.retrieve([_fact()])
    retriever.retrieve([_fact(text="Đau ngực tái diễn khi đi bộ.")])

    document_batch_sizes = [size for size in encoder.batch_sizes if size > 1]
    assert document_batch_sizes == [len(templates), 2]
    assert [size for size in encoder.batch_sizes if size == 1] == [1, 1]


def test_openrouter_bge_encoder_uses_existing_key_and_expected_request(monkeypatch):
    embeddings = FakeOpenRouterEmbeddings()
    client_arguments = {}

    def client_factory(**kwargs):
        client_arguments.update(kwargs)
        return SimpleNamespace(embeddings=embeddings)

    monkeypatch.setattr(
        retrieval_module,
        "get_settings",
        lambda: SimpleNamespace(
            openrouter_api_key="test-openrouter-key",
            soap_retrieval_model="baai/bge-m3",
            soap_retrieval_timeout_seconds=8.0,
            soap_retrieval_retries=0,
        ),
    )

    encoder = OpenRouterBGEEncoder(client_factory=client_factory)
    vectors = encoder.encode(["đau ngực", "khám tim mạch"])

    assert vectors == [[1.0, 1.0], [2.0, 1.0]]
    assert client_arguments == {
        "api_key": "test-openrouter-key",
        "base_url": "https://openrouter.ai/api/v1",
        "timeout": 8.0,
        "max_retries": 0,
        "default_headers": {"X-Title": "Clinical Scribe SOAP Retrieval"},
    }
    assert embeddings.calls == [
        {
            "model": "baai/bge-m3",
            "input": ["đau ngực", "khám tim mạch"],
            "encoding_format": "float",
            "extra_body": {
                "provider": {
                    "data_collection": "deny",
                    "allow_fallbacks": False,
                }
            },
        }
    ]


def test_openrouter_bge_encoder_requires_existing_api_key(monkeypatch):
    monkeypatch.setattr(
        retrieval_module,
        "get_settings",
        lambda: SimpleNamespace(
            openrouter_api_key="",
            soap_retrieval_model="baai/bge-m3",
            soap_retrieval_timeout_seconds=8.0,
            soap_retrieval_retries=0,
        ),
    )

    encoder = OpenRouterBGEEncoder(client_factory=lambda **_: None)

    with pytest.raises(DenseBackendUnavailable, match="OPENROUTER_API_KEY"):
        encoder.encode(["đau ngực"])
