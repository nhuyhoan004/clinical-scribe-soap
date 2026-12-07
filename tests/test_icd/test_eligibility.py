import pytest

from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence, SourceSpan
from src.icd.eligibility import assess_icd_eligibility
from src.transcript.models import SpeakerTurn, TranscriptNormalizationResult


def _normalization(*speakers: str) -> TranscriptNormalizationResult:
    turns = []
    cursor = 0
    for index, speaker in enumerate(speakers):
        text = f"turn {index}"
        turns.append(
            SpeakerTurn(
                speaker=speaker,
                text=text,
                normalized_start=cursor,
                normalized_end=cursor + len(text),
                original_start=cursor,
                original_end=cursor + len(text),
            )
        )
        cursor += len(text) + 1
    return TranscriptNormalizationResult(
        original_text="\n".join(turn.text for turn in turns),
        normalized_text="\n".join(turn.text for turn in turns),
        turns=turns,
        offset_map=[],
    )


def _fact(
    fact_id: str,
    assessment_type: str | None,
    *,
    turn_index: int = 0,
    concept: str | None = None,
    assertion: str = "present",
    temporality: str = "current",
) -> ClinicalFact:
    value = concept or fact_id
    return ClinicalFact(
        fact_id=fact_id,
        category="assessment",
        concept=value,
        text=value,
        assertion=assertion,
        temporality=temporality,
        assessment_type=assessment_type,
        evidence=[
            FactEvidence(
                turn_index=turn_index,
                quote=value,
                source_span=SourceSpan(start=0, end=len(value)),
            )
        ],
    )


def _output(*facts: ClinicalFact) -> ClinicalFactsOutput:
    return ClinicalFactsOutput(facts=list(facts))


def test_confirmed_diagnosis_is_eligible_and_uses_concept_as_query():
    result = assess_icd_eligibility(
        _output(_fact("A1", "confirmed_diagnosis", concept="acute bronchitis")), _normalization("doctor")
    )

    assert result.status == "eligible"
    assert result.assessments[0].status == "eligible"
    assert result.assessments[0].query_concept == "acute bronchitis"
    assert result.assessments[0].warning is None


def test_working_diagnosis_is_eligible_and_warns():
    result = assess_icd_eligibility(_output(_fact("A1", "working_diagnosis")), _normalization("doctor"))

    assert result.status == "eligible"
    assert result.assessments[0].warning


def test_differential_is_not_codable_but_undifferentiated_is_provisionally_eligible():
    result = assess_icd_eligibility(
        _output(_fact("D1", "differential"), _fact("U1", "undifferentiated")),
        _normalization("doctor"),
    )

    assert result.status == "eligible"
    assert [item.status for item in result.assessments] == ["not_codable", "eligible"]
    assert result.assessments[1].warning


def test_no_assessment_and_symptoms_only_are_no_assessment():
    symptom = ClinicalFact(
        fact_id="S1",
        category="symptom",
        concept="cough",
        text="cough",
        assertion="present",
        temporality="current",
        evidence=[FactEvidence(turn_index=0, quote="cough", source_span=SourceSpan(start=0, end=5))],
    )

    result = assess_icd_eligibility(_output(symptom), _normalization("patient"))

    assert result.status == "no_assessment"
    assert result.assessments == []


def test_patient_sourced_assessment_is_not_a_valid_icd_assessment():
    result = assess_icd_eligibility(
        _output(_fact("A1", "confirmed_diagnosis", turn_index=0)), _normalization("patient")
    )

    assert result.status == "no_assessment"
    assert result.assessments == []


def test_clinician_review_attestation_is_valid_doctor_provenance_for_icd():
    fact = _fact("A1", "confirmed_diagnosis", concept="acute bronchitis")
    fact = fact.model_copy(
        update={
            "evidence": [
                FactEvidence(
                    turn_index=0,
                    quote="acute bronchitis",
                    provenance="clinician_review",
                    review_key="review_a1",
                )
            ]
        }
    )

    result = assess_icd_eligibility(_output(fact), _normalization("patient"))

    assert result.status == "eligible"
    assert result.assessments[0].assessment_fact_id == "A1"


def test_mixed_assessments_retrieve_only_eligible_facts_in_resolved_order():
    result = assess_icd_eligibility(
        _output(
            _fact("A1", "confirmed_diagnosis", concept="confirmed one"),
            _fact("A2", "differential", concept="possible two"),
            _fact("A3", "working_diagnosis", concept="working three"),
        ),
        _normalization("doctor"),
    )

    assert result.status == "eligible"
    assert [item.assessment_fact_id for item in result.assessments] == ["A1", "A2", "A3"]
    assert [item.status for item in result.assessments] == ["eligible", "not_codable", "eligible"]
    assert [item.query_concept for item in result.assessments] == ["confirmed one", "possible two", "working three"]


def test_negated_confirmed_assessment_is_not_codable():
    result = assess_icd_eligibility(
        _output(_fact("A1", None, assertion="negated")),
        _normalization("doctor"),
    )

    assert result.status == "not_codable"
    assert result.assessments[0].status == "not_codable"
    assert "negated" in result.assessments[0].reason


@pytest.mark.parametrize("temporality", ["past", "resolved", "planned", "unknown"])
def test_non_current_assessment_is_not_codable(temporality):
    result = assess_icd_eligibility(
        _output(_fact("A1", "confirmed_diagnosis", temporality=temporality)),
        _normalization("doctor"),
    )

    assert result.status == "not_codable"
    assert result.assessments[0].status == "not_codable"
    assert temporality in result.assessments[0].reason


def test_uncertain_working_diagnosis_remains_provisionally_eligible():
    result = assess_icd_eligibility(
        _output(_fact("A1", "working_diagnosis", assertion="uncertain")),
        _normalization("doctor"),
    )

    assert result.status == "eligible"
    assert "chọn hoặc bỏ mã ICD" in (result.assessments[0].warning or "")
    assert result.assessments[0].warning
