import pytest

from src.icd.dense import DeterministicDenseStub
from src.icd.index import ICDCatalogIndex
from src.llm.base import LLMProviderError
from src.soap import SOAPComposer
from src.transcript.language import TranscriptLanguageValidation
from src.workflow.graph import build_clinical_note_graph
from tests.test_icd.test_index import _record, _write_catalog


def build_test_graph(**kwargs):
    kwargs.setdefault("soap_composer", SOAPComposer())
    return build_clinical_note_graph(**kwargs)


def allow_test_language(_: str) -> TranscriptLanguageValidation:
    return TranscriptLanguageValidation(
        language="vi",
        supported=True,
        vietnamese_score=1,
        english_score=0,
        reason="Explicit test bypass for non-language scenarios.",
    )


class ReadyGateway:
    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate(
            {
                "turns": [
                    {
                        "turn_index": 0,
                        "events": [
                            {
                                "evidence_quote": "cough",
                                "event_type": "symptom",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": None,
                                "qualifiers": [],
                            }
                        ],
                        "unresolved_quotes": [],
                    },
                    {
                        "turn_index": 1,
                        "events": [
                            {
                                "concept_quote": "acute pharyngitis",
                                "evidence_quote": "rule out acute pharyngitis",
                                "claim_quote": "rule out acute pharyngitis",
                                "event_type": "condition",
                                "polarity": "uncertain",
                                "temporal_status": "active",
                                "verification_status": "undifferentiated",
                                "qualifiers": [],
                            },
                            {
                                "evidence_quote": "take medicine",
                                "event_type": "care_action",
                                "polarity": "affirmed",
                                "temporal_status": "planned",
                                "verification_status": None,
                                "qualifiers": [],
                            },
                        ],
                        "unresolved_quotes": [],
                    },
                ]
            }
        )


class SubjectiveObjectiveGateway:
    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate(
            {
                "turns": [
                    {
                        "turn_index": 0,
                        "events": [
                            {
                                "evidence_quote": "cough",
                                "event_type": "symptom",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": None,
                                "qualifiers": [],
                            }
                        ],
                        "unresolved_quotes": [],
                    },
                    {
                        "turn_index": 1,
                        "events": [
                            {
                                "evidence_quote": "afebrile",
                                "event_type": "observation",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": None,
                                "qualifiers": [],
                            }
                        ],
                        "unresolved_quotes": [],
                    },
                ]
            }
        )


class FailingGateway:
    async def structured(self, prompt: str, output_schema):
        raise LLMProviderError("provider outage")


class ReviewSensitiveGateway:
    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate(
            {
                "turns": [
                    {
                        "turn_index": 0,
                        "events": [
                            {
                                "evidence_quote": "Tôi nghĩ mình bị viêm phổi",
                                "event_type": "patient_belief",
                                "polarity": "affirmed",
                            }
                        ],
                        "unresolved_quotes": [],
                    },
                    {
                        "turn_index": 1,
                        "events": [
                            {
                                "evidence_quote": "Có thể là viêm phổi",
                                "event_type": "condition",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": "confirmed",
                                "qualifiers": [],
                            }
                        ],
                        "unresolved_quotes": [],
                    },
                ]
            }
        )


class NeverCalledGateway:
    def __init__(self):
        self.calls = 0

    async def structured(self, prompt: str, output_schema):
        self.calls += 1
        raise AssertionError("Unsupported language must stop before the LLM")


class InvalidCandidateGateway:
    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate({"turns": [{"turn_index": 0, "events": [{"event_id": "LLM-ID"}]}]})


class ConfirmedGateway:
    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate(
            {
                "turns": [
                    {
                        "turn_index": 0,
                        "events": [
                            {
                                "evidence_quote": "cough",
                                "event_type": "symptom",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": None,
                                "qualifiers": [],
                            }
                        ],
                        "unresolved_quotes": [],
                    },
                    {
                        "turn_index": 1,
                        "events": [
                            {
                                "evidence_quote": "acute bronchitis",
                                "event_type": "condition",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": "confirmed",
                                "qualifiers": [],
                            },
                            {
                                "evidence_quote": "follow up",
                                "event_type": "care_action",
                                "polarity": "affirmed",
                                "temporal_status": "planned",
                                "verification_status": None,
                                "qualifiers": [],
                            },
                        ],
                        "unresolved_quotes": [],
                    },
                ]
            }
        )


class WorkingDiagnosisGateway:
    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate(
            {
                "turns": [
                    {
                        "turn_index": 0,
                        "events": [
                            {
                                "concept_quote": "đau đầu gối",
                                "evidence_quote": "đau đầu gối",
                                "event_type": "symptom",
                                "polarity": "affirmed",
                            }
                        ],
                    },
                    {
                        "turn_index": 1,
                        "events": [
                            {
                                "concept_quote": "bong gân đầu gối",
                                "evidence_quote": "có thể bong gân đầu gối",
                                "event_type": "condition",
                                "polarity": "uncertain",
                            },
                            {
                                "concept_quote": "theo dõi",
                                "evidence_quote": "sẽ theo dõi",
                                "event_type": "care_action",
                                "polarity": "affirmed",
                            },
                        ],
                    },
                ]
            }
        )


@pytest.mark.asyncio
async def test_canonical_graph_rejects_english_before_llm_call():
    gateway = NeverCalledGateway()
    graph = build_test_graph(
        llm_gateway=gateway,
    )

    result = await graph.ainvoke({"transcript": "BN: I have cough and fever.\nBS: Diagnosis is acute bronchitis."})

    assert result["workflow_status"] == "unsupported_language"
    assert result["language_validation"].language == "en"
    assert gateway.calls == 0
    assert result["clinical_facts"] is None


@pytest.mark.asyncio
async def test_clinical_note_graph_keeps_differential_a_and_skips_icd(tmp_path):
    source = tmp_path / "undifferentiated-catalog.jsonl"
    _write_catalog(source, [_record("J029", "J02.9", "Acute pharyngitis")])
    graph = build_test_graph(
        llm_gateway=ReadyGateway(),
        catalog=ICDCatalogIndex.ensure(source, tmp_path / "undifferentiated-index.db"),
        dense_strategy=DeterministicDenseStub({"possible acute pharyngitis": ["J029"]}),
        language_validator=allow_test_language,
    )

    result = await graph.ainvoke({"transcript": "BN: cough.\nBS: rule out acute pharyngitis. take medicine."})

    assert result["workflow_status"] == "pending_review"
    assert result["review_package"] is not None
    assert result["soap_output"].assessment[0].text == "acute pharyngitis"
    assert result["has_blocking_missing_fields"] is False
    assessment_warning = next(item for item in result["missing_fields"] if item.field == "assessment")
    assert assessment_warning.severity == "warning"
    assessment = next(event for event in result["clinical_events"].events if event.event_type == "condition")
    assert assessment.verification_status == "differential"
    assert result["icd_retrieval_status"] == "not_run"
    assert result["icd_suggestions"] == []
    warning_codes = {warning.code for warning in result["review_package"].review_warnings}
    assert "icd_not_suggested" in warning_codes


@pytest.mark.asyncio
async def test_clinical_note_graph_generates_partial_note_when_ap_are_absent():
    graph = build_test_graph(
        llm_gateway=SubjectiveObjectiveGateway(),
        language_validator=allow_test_language,
    )

    result = await graph.ainvoke({"transcript": "BN: cough.\nBS: afebrile."})

    assert result["workflow_status"] == "pending_review"
    assert result["has_blocking_missing_fields"] is False
    assert result["clarification_questions"] == []
    assert result["soap_output"].subjective
    assert result["soap_output"].objective
    assert result["soap_output"].assessment == []
    assert result["soap_output"].plan == []
    missing = {field.field: field.severity for field in result["missing_fields"]}
    assert missing["assessment"] == "warning"
    assert missing["plan"] == "warning"
    assert result["review_package"] is not None


@pytest.mark.asyncio
async def test_graph_prioritizes_missing_field_questions_before_review_sensitive_items():
    graph = build_test_graph(
        llm_gateway=ReviewSensitiveGateway(),
        language_validator=allow_test_language,
        review_mode="interactive",
    )

    result = await graph.ainvoke({"transcript": "BN: Tôi nghĩ mình bị viêm phổi.\nBS: Có thể là viêm phổi."})

    assert result["workflow_status"] == "needs_clarification"
    assert result["has_blocking_review_items"] is True
    assert result["ready_for_generation"] is False
    assert [question.field for question in result["clarification_questions"]] == ["chief_complaint"]
    assert len(result["actionable_review_items"]) == 1
    item = result["actionable_review_items"][0]
    assert item.issue_types == ["assertion_conflict"]
    assert item.related_field == "assessment"
    assert item.severity == "blocking"
    assert result["soap_output"] is None


@pytest.mark.asyncio
async def test_clinical_note_graph_stops_before_completeness_when_llm_fails():
    graph = build_test_graph(
        llm_gateway=FailingGateway(),
        language_validator=allow_test_language,
    )

    result = await graph.ainvoke({"transcript": "BN: cough."})

    assert result["workflow_status"] == "extraction_failed"
    assert "clinical_facts" in result
    assert result["missing_fields"] == []
    assert result["soap_output"] is None


@pytest.mark.asyncio
async def test_clinical_note_graph_rejects_provider_generated_fact_ids():
    graph = build_test_graph(
        llm_gateway=InvalidCandidateGateway(),
        language_validator=allow_test_language,
    )

    result = await graph.ainvoke({"transcript": "BN: cough."})

    assert result["workflow_status"] == "extraction_failed"
    assert result["extraction_status"] == "failed"
    assert result["clinical_facts"] is None
    assert result["event_extraction_issues"][0].issue_type == "structured_output_error"
    assert result["missing_fields"] == []
    assert result["soap_output"] is None


@pytest.mark.asyncio
async def test_graph_runs_canonical_icd_path_with_injected_catalog_and_dense_stub(tmp_path):
    source = tmp_path / "catalog.jsonl"
    _write_catalog(source, [_record("J209", "J20.9", "Acute bronchitis")])
    catalog = ICDCatalogIndex.ensure(source, tmp_path / "index.db")
    graph = build_test_graph(
        llm_gateway=ConfirmedGateway(),
        catalog=catalog,
        dense_strategy=DeterministicDenseStub({"acute bronchitis": ["J209"]}),
        language_validator=allow_test_language,
    )

    result = await graph.ainvoke({"transcript": "BN: cough.\nBS: acute bronchitis. follow up."})

    assert result["workflow_status"] == "pending_review"
    assert result["review_package"].status == "pending_review"
    assert result["icd_retrieval_status"] == "matched"
    assessment = next(event for event in result["clinical_events"].events if event.event_type == "condition")
    assert result["icd_suggestions"][0].assessment_fact_id == assessment.event_id
    assert result["icd_suggestions"][0].code == "J20.9"


@pytest.mark.asyncio
async def test_graph_suggests_provisional_icd_for_single_working_diagnosis(tmp_path):
    source = tmp_path / "working-diagnosis-catalog.jsonl"
    _write_catalog(source, [_record("S836", "S83.6", "Bong gân đầu gối")])
    catalog = ICDCatalogIndex.ensure(source, tmp_path / "working-diagnosis-index.db")
    dense_query = "bong gân đầu gối. Ngữ cảnh đã xác thực: có thể bong gân đầu gối"
    graph = build_test_graph(
        llm_gateway=WorkingDiagnosisGateway(),
        catalog=catalog,
        dense_strategy=DeterministicDenseStub({dense_query: ["S836"]}),
        language_validator=allow_test_language,
    )

    result = await graph.ainvoke({"transcript": "BN: đau đầu gối.\nBS: có thể bong gân đầu gối. sẽ theo dõi."})

    assessment = next(fact for fact in result["clinical_facts"].facts if fact.category == "assessment")
    assert assessment.assessment_type == "working_diagnosis"
    assert result["icd_eligibility"].status == "eligible"
    assert result["icd_retrieval_status"] == "matched"
    assert result["icd_suggestions"][0].code == "S83.6"
    assert result["icd_suggestions"][0].provisional is True
