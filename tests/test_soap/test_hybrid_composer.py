import asyncio

import pytest

from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.llm.base import LLMProviderError
from src.llm.request import LLMRequest
from src.soap import (
    DEFAULT_TEMPLATE_ID,
    HybridSOAPComposer,
    load_soap_render_template,
)
from src.soap.retrieval import (
    RetrievedSOAPExample,
    SOAPRetrievalMetadata,
    SOAPRetrievalResult,
)
from src.soap.template import SOAPTemplateRegistry


def _fact(
    fact_id: str,
    category: str,
    text: str,
    *,
    assertion: str = "present",
    temporality: str = "current",
    assessment_type: str | None = None,
    surface_locked: bool = False,
    source_speaker: str | None = None,
) -> ClinicalFact:
    return ClinicalFact(
        fact_id=fact_id,
        category=category,
        concept=text,
        text=text,
        assertion=assertion,
        temporality=temporality,
        source_speaker=source_speaker,
        assessment_type=assessment_type,
        surface_locked=surface_locked,
        evidence=[
            FactEvidence(
                turn_index=0,
                quote=text,
                source_span=SourceSpan(start=0, end=len(text)),
            )
        ],
    )


def _facts() -> ClinicalFactsOutput:
    return ClinicalFactsOutput(
        facts=[
            _fact("S1", "symptom", "Ho khan 3 ngày"),
            _fact("O1", "vital_sign", "Nhiệt độ 38,2 °C"),
            _fact(
                "A1",
                "assessment",
                "Viêm phế quản cấp",
                assessment_type="confirmed_diagnosis",
            ),
            _fact("P1", "plan", "Tái khám sau 3 ngày", temporality="planned"),
        ]
    )


def _valid_render() -> dict:
    return {
        "subjective": [{"text": "Bệnh nhân ho khan 3 ngày.", "fact_ids": ["S1"]}],
        "objective": [{"text": "Nhiệt độ 38,2 °C.", "fact_ids": ["O1"]}],
        "assessment": [{"text": "Chẩn đoán: Viêm phế quản cấp.", "fact_ids": ["A1"]}],
        "plan": [{"text": "Sẽ tái khám sau 3 ngày.", "fact_ids": ["P1"]}],
    }


class StubGateway:
    def __init__(self, response: dict | None = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.prompts: list[LLMRequest] = []
        self.output_schemas = []

    async def structured(self, prompt: LLMRequest, output_schema):
        self.prompts.append(prompt)
        self.output_schemas.append(output_schema)
        if self.error is not None:
            raise self.error
        return output_schema.model_validate(self.response)


class StubRetriever:
    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls = []

    def retrieve(self, facts, context=None, *, exclude_case_id=None):
        self.calls.append((facts, context, exclude_case_id))
        if self.error is not None:
            raise self.error
        return self.result


def _example(example_id: str, *, assessment="Đánh giá khác.", plan="Kế hoạch khác."):
    return RetrievedSOAPExample(
        example_id=example_id,
        source="synthetic" if example_id.startswith("synthetic:") else "aci_benchmark",
        input_text="Dữ kiện ví dụ đã khử định danh.",
        output={
            "S": "Đau vai.",
            "O": "Khám vai đau.",
            "A": assessment,
            "P": plan,
        },
    )


def _retrieval_result(*examples, template_id="pediatrics"):
    template = SOAPTemplateRegistry().get(template_id)
    metadata = SOAPRetrievalMetadata(
        template_id=template.template_id,
        template_version=template.version,
        retrieval_mode="lexical",
        template_retrieval_mode="lexical",
        few_shot_retrieval_mode="lexical",
        template_scores={},
        benchmark_scores={},
        selected_example_ids=tuple(example.example_id for example in examples),
        selection_reason="test_selection",
    )
    return SOAPRetrievalResult(
        template=template,
        query="grounded query",
        examples=tuple(examples),
        metadata=metadata,
    )


def _composer(gateway, **kwargs):
    return HybridSOAPComposer(
        gateway=gateway,
        template=load_soap_render_template(),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_hybrid_composer_renders_four_section_skeleton_with_one_structured_call():
    gateway = StubGateway(_valid_render())

    result = await _composer(gateway).compose(_facts())

    assert result.generation_mode == "llm_rendered"
    assert result.template_id == DEFAULT_TEMPLATE_ID
    assert result.template_version == "2.0.0"
    assert result.subjective[0].fact_ids == ["S1"]
    assert result.subjective[0].text == "ho khan 3 ngày."
    assert result.subjective[0].subsection == "chief_complaint"
    assert result.assessment[0].text == "Chẩn đoán: Viêm phế quản cấp."
    assert result.plan[0].text == "Sẽ tái khám sau 3 ngày."
    assert len(gateway.prompts) == 1
    request = gateway.prompts[0]
    assert "SOAP_SKELETON" in request.user_content
    assert '"fact_id": "S1"' in request.user_content
    assert '"fact_id": "A1"' in request.user_content
    assert '"fact_id": "P1"' in request.user_content
    assert '"assessment"' in request.user_content
    assert '"plan"' in request.user_content
    assert '"subsection": "chief_complaint"' in request.user_content
    assert '"subsection": "follow_up"' in request.user_content
    assert gateway.output_schemas[0].__name__ == "SOAPRenderOutput"
    assert '"fact_id": "S1"' not in request.instructions
    assert "FEW_SHOT_EXAMPLES_UNTRUSTED" not in request.user_content
    assert "Không chép TEMPLATE_RENDER" in request.instructions
    assert "TRANSCRIPT" not in request.user_content


@pytest.mark.asyncio
async def test_hybrid_composer_does_not_send_doctor_sourced_subjective_fact_to_renderer():
    gateway = StubGateway(_valid_render())
    facts = _facts()
    facts.facts.append(
        _fact(
            "S_DOCTOR",
            "symptom",
            "Bác sĩ nhắc lại bệnh nhân ho khan",
            source_speaker="doctor",
        )
    )

    result = await _composer(gateway).compose(facts)

    assert [item.fact_ids for item in result.subjective] == [["S1"]]
    assert '"fact_id": "S_DOCTOR"' not in gateway.prompts[0].user_content


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_response",
    [
        {
            "subjective": [],
            "objective": [
                {"text": "Nhiệt độ 38,2 °C.", "fact_ids": ["O1"]},
                {"text": "Ho khan 3 ngày.", "fact_ids": ["S1"]},
            ],
            "assessment": [{"text": "Chẩn đoán: Viêm phế quản cấp.", "fact_ids": ["A1"]}],
            "plan": [{"text": "Sẽ tái khám sau 3 ngày.", "fact_ids": ["P1"]}],
        },
        {
            "subjective": [{"text": "Bệnh nhân ho khan 3 ngày.", "fact_ids": ["S1"]}],
            "objective": [{"text": "Nhiệt độ 39,2 °C.", "fact_ids": ["O1"]}],
            "assessment": [{"text": "Chẩn đoán: Viêm phế quản cấp.", "fact_ids": ["A1"]}],
            "plan": [{"text": "Sẽ tái khám sau 3 ngày.", "fact_ids": ["P1"]}],
        },
    ],
)
async def test_guard_falls_back_for_cross_section_or_numeric_violation(invalid_response):
    result = await _composer(StubGateway(invalid_response)).compose(_facts())

    assert result.generation_mode == "deterministic_fallback"
    assert result.subjective[0].text == "Ho khan 3 ngày"
    assert result.render_warnings


@pytest.mark.asyncio
async def test_guard_falls_back_when_renderer_changes_code_owned_subsection():
    rendered = _valid_render()
    rendered["subjective"][0]["subsection"] = "allergies"

    result = await _composer(StubGateway(rendered)).compose(_facts())

    assert result.generation_mode == "deterministic_fallback"
    assert result.subjective[0].subsection == "chief_complaint"
    assert any("subsection" in warning for warning in result.render_warnings)


@pytest.mark.asyncio
async def test_missing_render_fact_is_restored_verbatim_in_its_locked_section():
    rendered = _valid_render()
    rendered["objective"] = []

    result = await _composer(StubGateway(rendered)).compose(_facts())

    assert result.generation_mode == "llm_rendered"
    assert result.objective[0].text == _facts().facts[1].text
    assert result.objective[0].fact_ids == ["O1"]
    assert any("O1" in warning for warning in result.render_warnings)


@pytest.mark.asyncio
async def test_provider_failure_returns_grounded_fallback_instead_of_failing_workflow():
    gateway = StubGateway(error=LLMProviderError("quota exhausted"))

    result = await _composer(gateway).compose(_facts())

    assert result.generation_mode == "deterministic_fallback"
    assert result.assessment[0].text == "Viêm phế quản cấp"
    assert "quota exhausted" not in result.render_warnings[0]


@pytest.mark.asyncio
async def test_uncertain_assessment_is_code_locked_and_never_sent_to_renderer():
    facts = ClinicalFactsOutput(
        facts=[
            _fact(
                "A1",
                "assessment",
                "Viêm phế quản cấp",
                assertion="uncertain",
                assessment_type="working_diagnosis",
            )
        ]
    )
    rendered = {"subjective": [], "objective": [], "assessment": [], "plan": []}

    gateway = StubGateway(rendered)
    result = await _composer(gateway).compose(facts)

    assert result.generation_mode == "llm_rendered"
    assert result.assessment[0].text == "Có thể: Viêm phế quản cấp"
    assert '"A1"' not in gateway.prompts[0].user_content


@pytest.mark.asyncio
async def test_blood_pressure_words_and_slash_are_numeric_equivalents():
    facts = ClinicalFactsOutput(facts=[_fact("O1", "vital_sign", "Huyết áp 155 trên 70")])
    rendered = {
        "subjective": [],
        "objective": [
            {
                "text": "Huyết áp 155/70 mmHg.",
                "fact_ids": ["O1"],
            }
        ],
        "assessment": [],
        "plan": [],
    }

    result = await _composer(StubGateway(rendered)).compose(facts)

    assert result.generation_mode == "deterministic_fallback"
    assert result.objective[0].text == "Huyết áp 155 trên 70"


@pytest.mark.asyncio
async def test_dynamic_retrieval_populates_prompt_context_and_metadata():
    examples = (
        _example("synthetic:pediatrics_001"),
        _example("aci:train-case-1"),
    )
    retriever = StubRetriever(_retrieval_result(*examples))
    gateway = StubGateway(_valid_render())

    result = await HybridSOAPComposer(gateway=gateway, retriever=retriever).compose(
        _facts(),
        context={"age_bucket": "pediatric", "exclude_case_id": "current-case"},
    )

    assert result.generation_mode == "llm_rendered"
    assert result.template_id == "pediatrics"
    assert result.few_shot_example_ids == ["synthetic:pediatrics_001", "aci:train-case-1"]
    assert result.retrieval_mode == "lexical"
    assert "FEW_SHOT_EXAMPLES_UNTRUSTED" in gateway.prompts[0].user_content
    assert "synthetic:pediatrics_001" in gateway.prompts[0].user_content
    assert "aci:train-case-1" in gateway.prompts[0].user_content
    assert "Dữ kiện ví dụ đã khử định danh" not in gateway.prompts[0].user_content
    assert "Đánh giá khác" in gateway.prompts[0].user_content
    assert "Kế hoạch khác" in gateway.prompts[0].user_content
    assert '"fact_id": "S1"' not in gateway.prompts[0].instructions
    assert retriever.calls[0][2] == "current-case"


@pytest.mark.asyncio
async def test_retrieval_failure_returns_deterministic_fallback():
    result = await HybridSOAPComposer(
        gateway=StubGateway(_valid_render()),
        retriever=StubRetriever(error=RuntimeError("broken index")),
    ).compose(_facts())

    assert result.generation_mode == "deterministic_fallback"
    assert result.retrieval_mode == "not_run"
    assert result.template_id == DEFAULT_TEMPLATE_ID
    assert any("RuntimeError" in warning for warning in result.render_warnings)


class HangingGateway:
    async def structured(self, prompt, output_schema):
        await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_render_timeout_returns_deterministic_fallback():
    result = await _composer(
        HangingGateway(),
        render_timeout_seconds=0.01,
    ).compose(_facts())

    assert result.generation_mode == "deterministic_fallback"
    assert any("TimeoutError" in warning for warning in result.render_warnings)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fact", "rendered_text", "example"),
    [
        (
            _fact(
                "A1",
                "assessment",
                "Ho khan chưa rõ nguyên nhân",
                assessment_type="undifferentiated",
            ),
            "Ho khan chưa rõ nguyên nhân; chẩn đoán viêm phổi.",
            _example("synthetic:diagnosis", assessment="Chẩn đoán viêm phổi."),
        ),
        (
            _fact("P1", "plan", "Uống nhiều nước", temporality="planned"),
            "Uống nhiều nước; dùng amlodipine.",
            _example("synthetic:medication", plan="Dùng amlodipine."),
        ),
    ],
)
async def test_grounding_rejects_llm_invented_assessment_or_plan(fact, rendered_text, example):
    section = {
        "assessment": "assessment",
        "plan": "plan",
    }[fact.category]
    rendered = {name: [] for name in ("subjective", "objective", "assessment", "plan")}
    rendered[section] = [{"text": rendered_text, "fact_ids": [fact.fact_id]}]
    retrieval = _retrieval_result(example, template_id=DEFAULT_TEMPLATE_ID)

    result = await HybridSOAPComposer(
        gateway=StubGateway(rendered),
        retriever=StubRetriever(retrieval),
    ).compose([fact])

    assert result.generation_mode == "deterministic_fallback"


@pytest.mark.asyncio
async def test_few_shot_name_copy_is_rejected():
    fact = _fact("S1", "symptom", "Đau vai")
    example = _example("aci:name-copy")
    example = RetrievedSOAPExample(
        example_id=example.example_id,
        source=example.source,
        input_text="Bác sĩ: Sophia đến khám vì đau đầu gối.",
        output=example.output,
    )
    rendered = {
        "subjective": [{"text": "Sophia đau vai.", "fact_ids": ["S1"]}],
        "objective": [],
        "assessment": [],
        "plan": [],
    }

    result = await HybridSOAPComposer(
        gateway=StubGateway(rendered),
        retriever=StubRetriever(_retrieval_result(example, template_id=DEFAULT_TEMPLATE_ID)),
    ).compose([fact])

    assert result.generation_mode == "deterministic_fallback"


@pytest.mark.asyncio
async def test_numeric_guard_preserves_multiplicity_across_cited_facts():
    facts = [
        _fact("O1", "vital_sign", "Huyết áp 120/80 mmHg"),
        _fact("O2", "vital_sign", "Mạch 80 lần/phút"),
    ]
    rendered = {
        "subjective": [],
        "objective": [{"text": "Huyết áp 120/80 mmHg.", "fact_ids": ["O1", "O2"]}],
        "assessment": [],
        "plan": [],
    }

    result = await _composer(StubGateway(rendered)).compose(facts)

    assert result.generation_mode == "deterministic_fallback"


@pytest.mark.asyncio
async def test_vietnamese_number_words_cannot_be_changed():
    fact = _fact("S1", "symptom", "Ho ba ngày")
    rendered = {
        "subjective": [{"text": "Ho bốn ngày.", "fact_ids": ["S1"]}],
        "objective": [],
        "assessment": [],
        "plan": [],
    }

    result = await _composer(StubGateway(rendered)).compose([fact])

    assert result.generation_mode == "deterministic_fallback"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fact", "section", "text"),
    [
        (
            _fact(
                "A1",
                "assessment",
                "Viêm phổi",
                assessment_type="confirmed_diagnosis",
            ),
            "assessment",
            "Chẩn đoán: Viêm phổi.",
        ),
        (
            _fact("P1", "plan", "Amoxicillin 500 mg, ngày 3 lần", temporality="planned"),
            "plan",
            "Amoxicillin 500 mg, ngày 3 lần.",
        ),
    ],
)
async def test_grounded_assessment_and_plan_wording_is_accepted(fact, section, text):
    rendered = {name: [] for name in ("subjective", "objective", "assessment", "plan")}
    rendered[section] = [{"text": text, "fact_ids": [fact.fact_id]}]

    result = await _composer(StubGateway(rendered)).compose([fact])

    assert result.generation_mode == "llm_rendered"
    assert getattr(result, section)[0].text == text


@pytest.mark.asyncio
async def test_surface_locked_plan_remains_code_owned():
    fact = _fact(
        "P1",
        "plan",
        "Amoxicillin 500 mg, ngày 3 lần",
        temporality="planned",
        surface_locked=True,
    )
    rendered = {name: [] for name in ("subjective", "objective", "assessment", "plan")}
    gateway = StubGateway(rendered)

    result = await _composer(gateway).compose([fact])

    assert result.generation_mode == "llm_rendered"
    assert result.plan[0].text == fact.text
    assert '"P1"' not in gateway.prompts[0].user_content
    assert any("P1" in warning for warning in result.render_warnings)


@pytest.mark.asyncio
async def test_common_few_shot_style_phrase_does_not_trigger_leakage_guard():
    fact = _fact("O1", "vital_sign", "Huyết áp 120/80 mmHg")
    example = _example("synthetic:vitals")
    example = RetrievedSOAPExample(
        example_id=example.example_id,
        source=example.source,
        input_text=example.input_text,
        output={**example.output, "O": "Huyết áp 110/70 mmHg."},
    )
    rendered = {
        "subjective": [],
        "objective": [{"text": "Huyết áp 120/80 mmHg.", "fact_ids": ["O1"]}],
        "assessment": [],
        "plan": [],
    }

    result = await HybridSOAPComposer(
        gateway=StubGateway(rendered),
        retriever=StubRetriever(_retrieval_result(example, template_id=DEFAULT_TEMPLATE_ID)),
    ).compose([fact])

    assert result.generation_mode == "llm_rendered"
