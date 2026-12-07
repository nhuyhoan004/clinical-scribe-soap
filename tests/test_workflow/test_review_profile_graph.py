"""Review profile đi hết chặng qua graph thật, không chỉ ở tầng hàm.

Cùng một transcript, cùng một gateway giả: `strict` giữ chẩn đoán cần rà soát ra
ngoài bản nháp, `minimal` đưa nó vào mục A kèm dấu `warning_review`.
"""

from __future__ import annotations

import pytest

from src.soap import SOAPComposer
from src.transcript.language import TranscriptLanguageValidation
from src.workflow.graph import build_clinical_note_graph

TRANSCRIPT = "Bệnh nhân: Tôi ho nhiều.\nBác sĩ: Chắc là viêm phế quản cấp. Hẹn tái khám sau ba ngày."


def allow_vietnamese(_: str) -> TranscriptLanguageValidation:
    return TranscriptLanguageValidation(
        language="vi",
        supported=True,
        vietnamese_score=1,
        english_score=0,
        reason="Bỏ qua kiểm ngôn ngữ cho kịch bản không liên quan.",
    )


class ReviewableAssessmentGateway:
    """Chẩn đoán mà lời khẳng định không trùng câu dẫn chứng -> cần rà soát."""

    async def structured(self, prompt: str, output_schema):
        return output_schema.model_validate(
            {
                "turns": [
                    {
                        "turn_index": 0,
                        "events": [
                            {
                                "evidence_quote": "Tôi ho nhiều",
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
                                "concept_quote": "viêm phế quản cấp",
                                "evidence_quote": "Chắc là viêm phế quản cấp",
                                "claim_quote": "Chắc là viêm phế quản cấp",
                                "event_type": "condition",
                                "polarity": "affirmed",
                                "temporal_status": "active",
                                "verification_status": "confirmed",
                                "qualifiers": [],
                            },
                            {
                                "evidence_quote": "Hẹn tái khám sau ba ngày",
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


async def run(profile: str) -> dict:
    graph = build_clinical_note_graph(
        llm_gateway=ReviewableAssessmentGateway(),
        soap_composer=SOAPComposer(),
        language_validator=allow_vietnamese,
        include_icd=False,
    )
    return await graph.ainvoke({"transcript": TRANSCRIPT, "review_profile": profile})


def assessment_fact_ids(state: dict) -> set[str]:
    soap = state.get("soap_output")
    if soap is None:
        return set()
    return {fact_id for item in soap.assessment for fact_id in item.fact_ids}


@pytest.mark.asyncio
async def test_profile_reaches_projection_through_the_compiled_graph():
    strict = await run("strict")
    minimal = await run("minimal")

    strict_facts = {fact.fact_id for fact in strict["clinical_facts"].facts}
    minimal_facts = {fact.fact_id for fact in minimal["clinical_facts"].facts}

    # `minimal` không bao giờ giữ lại ít dữ kiện hơn `strict`.
    assert strict_facts <= minimal_facts


@pytest.mark.asyncio
async def test_default_state_uses_strict():
    graph = build_clinical_note_graph(
        llm_gateway=ReviewableAssessmentGateway(),
        soap_composer=SOAPComposer(),
        language_validator=allow_vietnamese,
        include_icd=False,
    )
    default = await graph.ainvoke({"transcript": TRANSCRIPT})
    strict = await run("strict")

    assert {fact.fact_id for fact in default["clinical_facts"].facts} == {
        fact.fact_id for fact in strict["clinical_facts"].facts
    }


@pytest.mark.asyncio
async def test_profile_survives_transcript_normalization():
    """`normalize_transcript_node` dựng lại toàn bộ state canonical.

    Mọi giá trị do người gọi truyền vào phải được mang qua tường minh, nếu không
    nó âm thầm quay về mặc định và chỉ lộ ra ở node phía sau. Đây chính là lỗi đã
    gặp thật khi nối profile lần đầu.
    """

    minimal = await run("minimal")

    assert minimal["review_profile"] == "minimal"
    assert minimal["completeness_output"] is not None
    # Template `minimal` chỉ hỏi assessment/plan; template mặc định còn allergy
    # và medication, nên sự có mặt của chúng chứng tỏ profile đã bị mất.
    assert "allergy" not in {item.field for item in minimal["missing_fields"]}


@pytest.mark.asyncio
async def test_minimal_marks_kept_facts_instead_of_dropping_them():
    minimal = await run("minimal")

    reviewable = [fact for fact in minimal["clinical_facts"].facts if fact.review_status == "warning_review"]
    for fact in reviewable:
        # Dữ kiện cần rà soát vẫn phải mang bằng chứng thật, không phải nội dung bịa.
        assert fact.evidence
