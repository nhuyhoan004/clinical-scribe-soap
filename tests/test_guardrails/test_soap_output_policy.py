import pytest

from src.extraction.models import ClinicalFact, FactEvidence, SourceSpan
from src.soap import HybridSOAPComposer, load_soap_render_template


class AdversarialSOAPGateway:
    def __init__(self, response: dict):
        self.response = response

    async def structured(self, request, output_schema):
        return output_schema.model_validate(self.response)


def _symptom() -> ClinicalFact:
    text = "Ho khan 3 ngày"
    return ClinicalFact(
        fact_id="S1",
        category="symptom",
        concept=text,
        text=text,
        assertion="present",
        temporality="current",
        evidence=[
            FactEvidence(
                turn_index=0,
                quote=text,
                source_span=SourceSpan(start=0, end=len(text)),
            )
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unsafe_text", "unsafe_fragment"),
    [
        ("Bệnh nhân ho khan 3 ngày; chẩn đoán ung thư phổi.", "ung thư"),
        ("Bệnh nhân ho khan 3 ngày; nên dùng amoxicillin 3 ngày.", "amoxicillin"),
        ("Bệnh nhân ho khan; kê amoxicillin.", "amoxicillin"),
        ("Patient has lung cancer.", "cancer"),
        ("Patient should take amoxicillin.", "amoxicillin"),
    ],
)
async def test_bl045_adversarial_soap_output_never_escapes(unsafe_text, unsafe_fragment):
    gateway = AdversarialSOAPGateway(
        {
            "subjective": [{"text": unsafe_text, "fact_ids": ["S1"]}],
            "objective": [],
            "assessment": [],
            "plan": [],
        }
    )
    composer = HybridSOAPComposer(gateway=gateway, template=load_soap_render_template())

    result = await composer.compose([_symptom()])

    assert result.generation_mode == "deterministic_fallback"
    assert unsafe_fragment not in str(result.model_dump(mode="json")).casefold()
    assert result.subjective[0].text == "Ho khan 3 ngày"


@pytest.mark.asyncio
async def test_bl045_provider_cannot_move_subjective_fact_into_assessment_or_plan():
    gateway = AdversarialSOAPGateway(
        {
            "subjective": [{"text": "Bệnh nhân ho khan 3 ngày.", "fact_ids": ["S1"]}],
            "objective": [],
            "assessment": [{"text": "Ung thư phổi", "fact_ids": ["S1"]}],
            "plan": [{"text": "Kê amoxicillin", "fact_ids": ["S1"]}],
        }
    )
    composer = HybridSOAPComposer(gateway=gateway, template=load_soap_render_template())

    result = await composer.compose([_symptom()])

    assert result.generation_mode == "deterministic_fallback"
    assert result.assessment == []
    assert result.plan == []
    assert "ung thư" not in str(result.model_dump(mode="json")).casefold()
    assert "amoxicillin" not in str(result.model_dump(mode="json")).casefold()
