import pytest

from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.soap.composer import SOAPComposer, SOAPComposerError


def _fact(
    fact_id: str,
    category: str,
    text: str,
    *,
    source_speaker: str | None = None,
) -> ClinicalFact:
    return ClinicalFact(
        fact_id=fact_id,
        category=category,
        concept=text,
        text=text,
        assertion="present",
        temporality="planned" if category in {"plan", "investigation"} else "current",
        source_speaker=source_speaker,
        assessment_type="confirmed_diagnosis" if category == "assessment" else None,
        evidence=[
            FactEvidence(
                turn_index=0,
                quote=text,
                source_span=SourceSpan(start=0, end=len(text)),
            )
        ],
    )


@pytest.mark.asyncio
async def test_composer_maps_fact_categories_to_soap_sections():
    facts = ClinicalFactsOutput(
        facts=[
            _fact("S1", "symptom", "Ho khan ba ngày"),
            _fact("O1", "vital_sign", "Nhiệt độ 38 độ C"),
            _fact("A1", "assessment", "Viêm phế quản cấp"),
            _fact("P1", "plan", "Tái khám sau ba ngày"),
        ]
    )

    result = await SOAPComposer().compose(facts)

    assert result.subjective[0].fact_ids == ["S1"]
    assert result.objective[0].fact_ids == ["O1"]
    assert result.assessment[0].fact_ids == ["A1"]
    assert result.plan[0].fact_ids == ["P1"]
    assert result.assessment[0].text == "Viêm phế quản cấp"
    assert result.plan[0].text == "Tái khám sau ba ngày"
    assert result.subjective[0].subsection == "chief_complaint"
    assert result.objective[0].subsection == "vital_signs"
    assert result.assessment[0].subsection == "clinical_assessment"
    assert result.plan[0].subsection == "follow_up"


@pytest.mark.asyncio
async def test_composer_organizes_and_orders_facts_by_clinical_subsection():
    history = _fact("S2", "past_medical_history", "Tiền sử viêm dạ dày")
    denied = _fact("S3", "symptom", "Không khó thở").model_copy(update={"assertion": "negated"})
    exam = _fact("O2", "physical_exam", "Họng đỏ")
    result = await SOAPComposer().compose(
        [
            history,
            denied,
            exam,
            _fact("S1", "symptom", "Đau họng 3 ngày"),
            _fact("O1", "vital_sign", "Nhiệt độ 38.5 °C"),
            _fact("P2", "investigation", "Xét nghiệm công thức máu"),
            _fact("P1", "plan", "Uống nhiều nước ấm"),
        ]
    )

    assert [item.subsection for item in result.subjective] == [
        "chief_complaint",
        "past_medical_history",
        "review_of_systems",
    ]
    assert [item.subsection for item in result.objective] == ["vital_signs", "physical_exam"]
    assert [item.subsection for item in result.plan] == ["treatment", "additional_testing"]


@pytest.mark.asyncio
async def test_composer_routes_urgent_return_precaution_to_follow_up_not_treatment():
    result = await SOAPComposer().compose(
        [
            _fact("P1", "plan", "Nên hạn chế rượu bia"),
            _fact("P2", "plan", "Tránh tự dùng thuốc giảm đau chống viêm"),
            _fact("P3", "plan", "Kê thuốc giảm tiết acid cho bệnh nhân dùng"),
            _fact(
                "P4",
                "plan",
                "Đi ngoài phân đen hoặc đau bụng tăng nhiều thì cần đi khám ngay",
            ),
        ]
    )

    assert [item.fact_ids for item in result.plan if item.subsection == "treatment"] == [
        ["P1"],
        ["P2"],
        ["P3"],
    ]
    assert [item.fact_ids for item in result.plan if item.subsection == "follow_up"] == [["P4"]]


@pytest.mark.asyncio
async def test_composer_preserves_single_grounded_assessment_verbatim():
    text = "Không có bằng chứng viêm phổi"
    fact = _fact("A1", "assessment", text).model_copy(update={"assertion": "negated", "assessment_type": None})

    result = await SOAPComposer().compose([fact])

    assert result.assessment[0].text == text


@pytest.mark.asyncio
async def test_composer_preserves_uncertainty_cue_from_atomic_assessment_text():
    fact = _fact("A1", "assessment", "chưa xác định chẩn đoán").model_copy(
        update={
            "concept": "xác định chẩn đoán",
            "assertion": "uncertain",
            "assessment_type": "undifferentiated",
        }
    )

    result = await SOAPComposer().compose([fact])

    assert result.assessment[0].text == "chưa xác định chẩn đoán"


@pytest.mark.asyncio
async def test_composer_groups_facts_from_the_same_grounded_context():
    text = "Ho khan ba ngày và đau họng"
    result = await SOAPComposer().compose([_fact("S1", "symptom", text), _fact("S2", "symptom", text)])

    assert result.subjective[0].text == text
    assert result.subjective[0].fact_ids == ["S1", "S2"]


@pytest.mark.asyncio
async def test_composer_removes_redundant_patient_prefix_from_subjective():
    result = await SOAPComposer().compose(
        [
            _fact("S1", "symptom", "Bệnh nhân đau đầu gối phải"),
            _fact("S2", "symptom", "Bệnh nhân cho biết đã uống ibuprofen"),
        ]
    )

    assert [item.text for item in result.subjective] == [
        "đau đầu gối phải",
        "đã uống ibuprofen",
    ]


@pytest.mark.asyncio
async def test_composer_excludes_doctor_sourced_facts_from_subjective():
    result = await SOAPComposer().compose(
        [
            _fact("S_PATIENT", "symptom", "Bệnh nhân ho khan", source_speaker="patient"),
            _fact("S_DOCTOR", "symptom", "Bệnh nhân ho khan", source_speaker="doctor"),
            _fact("O_DOCTOR", "physical_exam", "Phổi thông khí rõ", source_speaker="doctor"),
        ]
    )

    assert [item.fact_ids for item in result.subjective] == [["S_PATIENT"]]
    assert [item.fact_ids for item in result.objective] == [["O_DOCTOR"]]


@pytest.mark.asyncio
async def test_composer_keeps_distinct_atomic_facts_in_separate_items():
    first = _fact("O1", "physical_exam", "Không đỏ quanh vết thương")
    second = _fact("O2", "physical_exam", "Không có dịch")

    result = await SOAPComposer().compose([first, second])

    assert [item.text for item in result.objective] == [first.text, second.text]
    assert [item.fact_ids for item in result.objective] == [["O1"], ["O2"]]


@pytest.mark.asyncio
async def test_composer_rejects_failed_fact_output():
    with pytest.raises(SOAPComposerError, match="failed"):
        await SOAPComposer().compose(ClinicalFactsOutput(status="failed"))


@pytest.mark.asyncio
async def test_composer_uses_static_human_review_disclaimer():
    result = await SOAPComposer().compose([])

    assert "bác sĩ" in result.disclaimer
    assert "xác nhận" in result.disclaimer
