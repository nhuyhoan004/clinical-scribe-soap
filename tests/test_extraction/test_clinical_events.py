from __future__ import annotations

import asyncio
import json

import pytest

from src.extraction.concepts import canonicalize_concept, enrich_concept_from_claim
from src.extraction.downstream_projection import project_events_for_downstream
from src.extraction.event_models import CandidateEventsLLMOutput, ProviderEventsLLMOutput
from src.extraction.extractor import ClinicalEventExtractor, SparseV5Extractor
from src.extraction.extractor_support import (
    _build_clause_ledger,
    _clinical_atom_spans,
    _composite_evidence_fragments,
    _estimated_clause_count,
    _extract_candidate_qualifiers,
    _hydrate_provider_response,
    _qualifier_is_in_event_scope,
)
from src.extraction.grounding import (
    _complete_atomic_evidence,
    _coordinated_action_scope,
    _QuoteMatch,
    resolve_and_ground_clinical_events,
)
from src.soap import SOAPComposer
from src.transcript import normalize_transcript


def _symptom_event(**updates):
    event = {
        "evidence_quote": "ho khan",
        "event_type": "symptom",
        "polarity": "affirmed",
        "temporal_status": "active",
        "verification_status": None,
        "qualifiers": [{"kind": "duration", "quote": "3 ngày"}],
    }
    event.update(updates)
    if "claim_quote" not in updates:
        event["claim_quote"] = (
            "Tôi ho khan 3 ngày"
            if event["evidence_quote"] == "ho khan" and event["qualifiers"] == [{"kind": "duration", "quote": "3 ngày"}]
            else event["evidence_quote"]
        )
    return event


def _planned_medication(**updates):
    event = {
        "evidence_quote": "tôi sẽ kê đơn meloxicam",
        "event_type": "medication",
        "polarity": "affirmed",
        "temporal_status": "planned",
        "verification_status": None,
        "qualifiers": [],
    }
    event.update(updates)
    event.setdefault("claim_quote", event["evidence_quote"])
    return event


def _output(*turns):
    return CandidateEventsLLMOutput.model_validate({"turns": list(turns)})


def _turn(turn_index: int, events=None, unresolved_quotes=None):
    return {
        "turn_index": turn_index,
        "events": events or [],
        "unresolved_quotes": unresolved_quotes or [],
    }


def _resolve(raw: str, *turns):
    return resolve_and_ground_clinical_events(
        _output(*turns),
        raw,
        normalize_transcript(raw),
    )


def test_event_and_qualifier_are_grounded_to_raw_source():
    raw = "BN: Tôi ho khan 3 ngày."
    result = _resolve(raw, _turn(0, [_symptom_event()]))

    assert result.status == "success"
    event = result.events[0]
    assert result.turn_decisions[0].turn_index == 0
    assert result.turn_decisions[0].decision == "facts"
    evidence = event.evidence[0]
    assert raw[evidence.mention_span.start : evidence.mention_span.end] == "ho khan"
    qualifier = event.qualifiers[0]
    assert raw[qualifier.source_span.start : qualifier.source_span.end] == "3 ngày"
    assert qualifier.normalized.value == 3
    assert qualifier.normalized.unit == "day"
    assert event.documentation_context == "patient_report"
    assert raw[evidence.context_span.start : evidence.context_span.end] == "Tôi ho khan 3 ngày"
    assert event.display_text == "Bệnh nhân ho khan 3 ngày"
    assert event.claim_resolution == "subject_completed"


def test_doctor_repeated_symptom_stays_in_subjective_context():
    raw = "BS: Tôi nhắc lại bệnh nhân đang ho khan."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                _symptom_event(
                    evidence_quote="ho khan",
                    claim_quote="bệnh nhân đang ho khan",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert len(result.events) == 1
    assert result.events[0].documentation_context == "patient_report"
    assert result.events[0].source_speaker == "doctor"
    assert not any(issue.issue_type == "provenance_conflict" for issue in result.issues)


def test_patient_anaphor_does_not_borrow_clinical_object_from_doctor_turn():
    raw = (
        "BS: Bạn đau khuỷu tay phải và có tiền sử cao huyết áp. Chuyện gì đã xảy ra?\n"
        "BN: Đột nhiên nó bắt đầu đau khi tôi ném bóng."
    )
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                _symptom_event(
                    evidence_quote="bắt đầu đau",
                    claim_quote="Đột nhiên nó bắt đầu đau khi tôi ném bóng",
                    concept_quote="đau",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert len(result.events) == 1
    event = result.events[0]
    assert event.source_speaker == "patient"
    assert event.claim_resolution != "cross_turn_resolved"
    assert "huyết áp" not in event.display_text
    assert all(item.turn_index == 1 for item in event.evidence)


def test_body_site_parser_does_not_treat_bat_dau_as_head():
    qualifiers = _extract_candidate_qualifiers(
        "symptom",
        "Đột nhiên nó bắt đầu đau khi tôi ném bóng",
        evidence_quote="bắt đầu đau",
    )

    assert not any(item.kind == "body_site" for item in qualifiers)
    assert (
        enrich_concept_from_claim(
            "đau",
            "Đột nhiên nó bắt đầu đau khi tôi ném bóng",
            "symptom",
        )
        == "đau"
    )


def test_unique_claim_quote_disambiguates_repeated_evidence():
    raw = "BS: Tôi nhắc lại meloxicam; tôi sẽ kê meloxicam hôm nay."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                _planned_medication(
                    evidence_quote="meloxicam",
                    claim_quote="tôi sẽ kê meloxicam hôm nay",
                )
            ],
        ),
    )

    assert len(result.events) == 1
    evidence = result.events[0].evidence[0]
    assert raw[evidence.context_span.start : evidence.context_span.end] == "tôi sẽ kê meloxicam hôm nay"
    assert any(issue.issue_type == "normalized_quote_recovered" for issue in result.issues)


def test_short_answer_uses_embedded_question_instead_of_discourse_prefix():
    question = "Cảm ơn bạn, bạn có cảm thấy khó thở không?"
    raw = f"BS: {question}\nBN: Có."
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                _symptom_event(
                    evidence_quote="Có",
                    claim_quote="Có",
                    qualifiers=[],
                    antecedent={
                        "anaphor_quote": "Có",
                        "antecedent_turn_index": 0,
                        "antecedent_quote": question,
                    },
                )
            ],
        ),
    )

    assert len(result.events) == 1
    assert result.events[0].display_text == "Bệnh nhân cảm thấy khó thở"


def test_stable_event_ids_do_not_depend_on_output_order():
    raw = "BN: Tôi ho khan 3 ngày và đau họng."
    cough = _symptom_event()
    throat = _symptom_event(evidence_quote="đau họng", qualifiers=[])

    first = _resolve(raw, _turn(0, [cough, throat]))
    second = _resolve(raw, _turn(0, [throat, cough]))

    assert [event.event_id for event in first.events] == [event.event_id for event in second.events]


def test_patient_condition_cannot_become_trusted_clinician_assessment():
    raw = "BN: Tôi nghĩ mình bị viêm phổi."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "viêm phổi",
                    "claim_quote": "Tôi nghĩ mình bị viêm phổi",
                    "event_type": "condition",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": "working",
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.status == "degraded"
    assert result.events[0].event_type == "patient_belief"
    assert result.events[0].documentation_context == "patient_report"
    assert result.events[0].validation_status == "accepted_with_warning"
    assert result.events[0].verification_status == "not_applicable"
    assert result.unresolved_spans == []
    facts = project_events_for_downstream(result).facts
    assert len(facts) == 1
    assert facts[0].category == "other"
    assert not any(fact.category == "assessment" for fact in facts)


def test_invalid_qualifier_is_removed_without_losing_event():
    raw = "BN: Tôi ho khan 3 ngày."
    event = _symptom_event(qualifiers=[{"kind": "dose", "quote": "3 ngày"}])
    result = _resolve(raw, _turn(0, [event]))

    assert result.status == "degraded"
    assert len(result.events) == 1
    assert result.events[0].qualifiers == []
    assert result.issues[0].issue_type == "invalid_qualifier_type"


def test_model_unresolved_quote_is_preserved_with_raw_span():
    raw = "BN: Tôi không dị ứng thuốc và hiện không dùng thuốc."
    result = _resolve(raw, _turn(0, unresolved_quotes=["không dị ứng thuốc và hiện không dùng thuốc"]))

    assert result.status == "degraded"
    unresolved = result.unresolved_spans[0]
    assert unresolved.reason == "model_unresolved"
    assert raw[unresolved.source_span.start : unresolved.source_span.end] == unresolved.quote


def test_missing_turn_output_is_detected():
    raw = "BN: Tôi ho.\nBS: Họng đỏ."
    result = _resolve(raw, _turn(0, [_symptom_event(evidence_quote="ho", qualifiers=[])]))

    assert result.status == "degraded"
    assert any(issue.issue_type == "missing_turn_output" and issue.turn_index == 1 for issue in result.issues)


def test_bounded_punctuation_recovery_keeps_event_with_warning():
    raw = "BN: Tôi ho khan."
    result = _resolve(raw, _turn(0, [_symptom_event(evidence_quote="HO KHAN", qualifiers=[])]))

    assert result.events[0].validation_status == "accepted_with_warning"
    assert any(issue.issue_type == "normalized_quote_recovered" for issue in result.issues)


def test_ungrounded_candidate_is_retained_for_review_instead_of_dropped():
    raw = "BS: HA một hai mươi trên tám mươi."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Huyết áp 120/80 mmHg",
                    "event_type": "observation",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.status == "degraded"
    assert result.events == []
    candidate = result.review_candidates[0]
    assert candidate.evidence_alignment == "not_grounded"
    assert candidate.reason == "evidence_not_located"
    assert candidate.criticality == "routine"
    assert candidate.suggested_action == "verify_edit_or_delete"


def test_wrong_turn_is_recovered_from_unique_source_complete_doctor_claim():
    raw = "BS: Tôi sẽ kê đơn meloxicam 15 mg.\nBN: Tôi chưa từng dùng meloxicam."
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                _planned_medication(
                    qualifiers=[{"kind": "dose", "quote": "15 mg"}],
                    claim_quote="Tôi sẽ kê đơn meloxicam 15 mg",
                )
            ],
        ),
    )

    assert result.review_candidates == []
    event = result.events[0]
    assert event.evidence[0].turn_index == 0
    assert event.validation_status == "accepted_with_warning"
    assert raw[event.evidence[0].mention_span.start : event.evidence[0].mention_span.end] == ("Tôi sẽ kê đơn meloxicam")
    assert raw[event.qualifiers[0].source_span.start : event.qualifiers[0].source_span.end] == "15 mg"
    assert any(issue.issue_type == "turn_index_recovered" for issue in result.issues)


def test_wrong_turn_is_not_recovered_to_incompatible_patient_speaker():
    raw = "BN: Tôi sẽ dùng meloxicam.\nBS: Kế hoạch chưa xác định."
    result = _resolve(
        raw,
        _turn(0),
        _turn(1, [_planned_medication(evidence_quote="Tôi sẽ dùng meloxicam")]),
    )

    assert result.events == []
    assert len(result.review_candidates) == 1


def test_wrong_turn_is_not_recovered_when_multiple_doctor_turns_match():
    raw = "BS: Tôi sẽ kê đơn meloxicam.\nBN: Tôi đồng ý.\nBS: Tôi sẽ kê đơn meloxicam."
    result = _resolve(
        raw,
        _turn(0),
        _turn(1, [_planned_medication()]),
        _turn(2),
    )

    assert result.events == []
    assert len(result.review_candidates) == 1


def test_ambiguous_quote_in_declared_turn_does_not_search_other_turns():
    raw = "BS: đau, đau.\nBN: đau."
    observation = {
        "evidence_quote": "đau",
        "event_type": "observation",
        "polarity": "affirmed",
        "temporal_status": "active",
        "verification_status": None,
        "qualifiers": [],
    }
    result = _resolve(raw, _turn(0, [observation]), _turn(1))

    assert result.events == []
    assert result.review_candidates[0].evidence_alignment == "ambiguous"


def test_planned_medication_qualifier_outside_claim_is_not_attached_and_blocks():
    raw = "BS: Tôi sẽ kê đơn meloxicam, liều 15 mg."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                _planned_medication(
                    qualifiers=[{"kind": "dose", "quote": "15 mg"}],
                )
            ],
        ),
    )

    event = result.events[0]
    assert event.evidence[0].turn_index == 0
    assert event.validation_status == "needs_review"
    assert event.qualifiers == []
    issue_types = {issue.issue_type for issue in result.issues}
    assert "qualifier_quote_not_found" in issue_types
    assert "safety_qualifier_missing" in issue_types


def test_wrong_condition_turn_is_recovered_to_patient_and_reclassified():
    raw = "BS: Chúng ta cần khám thêm.\nBN: Tôi nghĩ mình bị viêm phổi."
    # Simulate the LLM placing the patient quote in the doctor output record.
    misplaced = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Tôi nghĩ mình bị viêm phổi",
                    "event_type": "condition",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": "working",
                    "qualifiers": [],
                }
            ],
        ),
        _turn(1),
    )

    event = misplaced.events[0]
    assert event.event_type == "patient_belief"
    assert event.evidence[0].turn_index == 1
    assert event.validation_status == "accepted_with_warning"
    assert {"turn_index_recovered", "patient_condition_reclassified"} <= {
        issue.issue_type for issue in misplaced.issues
    }
    assert project_events_for_downstream(misplaced).facts[0].category == "other"


def test_patient_conditions_answering_history_question_are_reclassified_as_history():
    raw = (
        "BS: Trước đây bác đã được chẩn đoán bệnh nền nào chưa?\n"
        "BN: Tôi đã được chẩn đoán mỡ máu cao, ngoài ra chưa phát hiện bệnh nào khác."
    )
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                {
                    "evidence_quote": "Tôi đã được chẩn đoán mỡ máu cao",
                    "event_type": "condition",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": "confirmed",
                    "qualifiers": [],
                },
                {
                    "evidence_quote": "chưa phát hiện bệnh nào khác",
                    "event_type": "condition",
                    "polarity": "negated",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                },
            ],
        ),
    )

    assert result.status == "degraded"
    assert {event.event_type for event in result.events} == {"history"}
    assert {event.documentation_context for event in result.events} == {"patient_report"}
    assert {event.verification_status for event in result.events} == {"not_applicable"}
    assert result.unresolved_spans == []
    assert not any(issue.issue_type == "provenance_conflict" for issue in result.issues)
    assert all(event.validation_status == "accepted_with_warning" for event in result.events)
    assert all(issue.issue_type == "patient_condition_reclassified" for issue in result.issues)
    assert {fact.category for fact in project_events_for_downstream(result).facts} == {"past_medical_history"}


def test_current_condition_after_history_question_becomes_patient_belief():
    raw = (
        "BS: Trước đây bác đã được chẩn đoán bệnh nền nào chưa?\n"
        "BN: Trước đây không có, nhưng hiện tại tôi đang bị viêm phổi."
    )
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                {
                    "evidence_quote": "hiện tại tôi đang bị viêm phổi",
                    "event_type": "condition",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": "confirmed",
                    "qualifiers": [],
                }
            ],
        ),
    )

    event = result.events[0]
    assert event.event_type == "patient_belief"
    assert event.documentation_context == "patient_report"
    assert event.verification_status == "not_applicable"
    assert event.validation_status == "accepted_with_warning"
    assert any(issue.issue_type == "patient_condition_reclassified" for issue in result.issues)
    facts = project_events_for_downstream(result).facts
    assert [fact.category for fact in facts] == ["other"]


def test_ambiguous_condition_after_history_question_becomes_patient_belief():
    raw = "BS: Trước đây bác đã được chẩn đoán bệnh nền nào chưa?\nBN: Tôi có mỡ máu cao."
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                {
                    "evidence_quote": "Tôi có mỡ máu cao",
                    "event_type": "condition",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": "confirmed",
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.events[0].event_type == "patient_belief"
    assert result.events[0].validation_status == "accepted_with_warning"
    assert project_events_for_downstream(result).facts[0].category == "other"


def test_established_active_condition_under_treatment_is_reclassified_as_history():
    raw = "BS: Bác có bệnh nền hoặc tiền sử bệnh gì không?\nBN: Tôi đang điều trị tăng huyết áp."
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                {
                    "evidence_quote": "Tôi đang điều trị tăng huyết áp",
                    "event_type": "condition",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": "confirmed",
                    "qualifiers": [],
                }
            ],
        ),
    )

    event = result.events[0]
    assert event.event_type == "history"
    assert event.temporal_status == "active"
    assert event.validation_status == "accepted_with_warning"
    assert not any(issue.issue_type == "provenance_conflict" for issue in result.issues)
    assert any(issue.issue_type == "patient_condition_reclassified" for issue in result.issues)


def test_patient_self_diagnosis_after_history_question_becomes_patient_belief():
    raw = "BS: Trước đây bác đã được chẩn đoán bệnh nền nào chưa?\nBN: Tôi nghĩ mình bị viêm phổi."
    result = _resolve(
        raw,
        _turn(0),
        _turn(
            1,
            [
                {
                    "evidence_quote": "Tôi nghĩ mình bị viêm phổi",
                    "event_type": "condition",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": "working",
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.events[0].event_type == "patient_belief"
    assert result.events[0].validation_status == "accepted_with_warning"
    assert not any(issue.issue_type == "provenance_conflict" for issue in result.issues)
    assert project_events_for_downstream(result).facts[0].category == "other"


def test_generic_small_talk_is_not_accepted_as_patient_belief():
    raw = "BN: Tôi có thể tốt hơn, tôi đã chuyển ra khỏi thành phố."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Tôi có thể tốt hơn",
                    "claim_quote": "Tôi có thể tốt hơn, tôi đã chuyển ra khỏi thành phố",
                    "event_type": "patient_belief",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.events == []
    assert result.turn_decisions[0].decision == "no_fact"
    assert any(issue.issue_type == "non_clinical_fragment" for issue in result.issues)


@pytest.mark.parametrize(
    ("raw", "evidence"),
    [
        ("BN: Tôi đến khám vì phù hai chân về chiều.", "phù hai chân về chiều"),
        ("BN: Gần đây tôi dễ hụt hơi hơn trước.", "hụt hơi"),
        ("BN: Có một lần tôi suýt ngất khi đứng dậy nhanh.", "suýt ngất khi đứng dậy nhanh"),
    ],
)
def test_enc009_subjective_symptoms_are_not_filtered_as_non_clinical(raw, evidence):
    claim = raw.split(": ", 1)[1].rstrip(".")
    result = _resolve(
        raw,
        _turn(
            0,
            [
                _symptom_event(
                    evidence_quote=evidence,
                    claim_quote=claim,
                    qualifiers=[],
                )
            ],
        ),
    )

    assert len(result.events) == 1
    assert project_events_for_downstream(result).facts[0].category == "symptom"
    assert not any(issue.issue_type == "non_clinical_fragment" for issue in result.issues)


def test_ambiguous_pronoun_candidate_becomes_unresolved_decision():
    raw = "BN: Gần đây nó nặng hơn."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "nó nặng hơn",
                    "claim_quote": "Gần đây nó nặng hơn",
                    "event_type": "symptom",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.events[0].validation_status == "needs_review"
    assert result.unresolved_spans
    assert result.turn_decisions[0].decision == "unresolved"
    assert any(issue.issue_type == "incomplete_claim" for issue in result.issues)


@pytest.mark.asyncio
async def test_patient_diagnosis_is_rendered_only_in_subjective():
    raw = "BN: Tôi nghĩ mình bị viêm phổi.\nBS: Tôi cần khám thêm trước khi chẩn đoán."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Tôi nghĩ mình bị viêm phổi",
                    "event_type": "condition",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": "working",
                    "qualifiers": [],
                }
            ],
        ),
        _turn(1),
    )

    soap = await SOAPComposer().compose(project_events_for_downstream(result))

    assert [item.text for item in soap.subjective] == ["bị viêm phổi"]
    assert soap.assessment == []


def test_doctor_condition_remains_a_clinician_assessment():
    raw = "BS: Tôi chẩn đoán viêm phổi."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "chẩn đoán viêm phổi",
                    "event_type": "condition",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": "confirmed",
                    "qualifiers": [],
                }
            ],
        ),
    )

    event = result.events[0]
    assert event.event_type == "condition"
    assert event.documentation_context == "clinician_assessment"
    assert event.validation_status == "accepted"
    fact = project_events_for_downstream(result).facts[0]
    assert fact.category == "assessment"
    assert fact.assessment_type == "confirmed_diagnosis"


def test_single_tentative_doctor_diagnosis_is_working_not_differential():
    claim = "Tôi nghĩ đầu gối của anh có thể bị bong gân phần mềm"
    result = _resolve(
        f"BS: {claim}.",
        _turn(
            0,
            [
                {
                    "concept_quote": "bong gân phần mềm",
                    "evidence_quote": "có thể bị bong gân phần mềm",
                    "claim_quote": claim,
                    "event_type": "condition",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    event = result.events[0]
    fact = project_events_for_downstream(result).facts[0]
    assert event.verification_status == "working"
    assert fact.assessment_type == "working_diagnosis"


def test_explicit_rule_out_diagnosis_remains_differential():
    claim = "Cần loại trừ viêm phổi"
    result = _resolve(
        f"BS: {claim}.",
        _turn(
            0,
            [
                {
                    "concept_quote": "viêm phổi",
                    "evidence_quote": claim,
                    "claim_quote": claim,
                    "event_type": "condition",
                    "polarity": "uncertain",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    event = result.events[0]
    fact = project_events_for_downstream(result).facts[0]
    assert event.verification_status == "differential"
    assert fact.assessment_type == "differential"


def test_negated_clinician_assessment_projects_without_assessment_type():
    result = _resolve(
        "BS: Không có viêm phổi.",
        _turn(
            0,
            [
                {
                    "evidence_quote": "Không có viêm phổi",
                    "event_type": "condition",
                    "polarity": "negated",
                    "temporal_status": "active",
                    "verification_status": "refuted",
                    "qualifiers": [],
                }
            ],
        ),
    )

    fact = project_events_for_downstream(result).facts[0]
    assert fact.category == "assessment"
    assert fact.assertion == "negated"
    assert fact.assessment_type is None


def test_clear_source_negation_normalizes_wrong_structured_label():
    raw = "BN: Tôi không khó thở."
    result = _resolve(raw, _turn(0, [_symptom_event(evidence_quote="không khó thở", qualifiers=[])]))

    assert result.events[0].validation_status == "accepted_with_warning"
    assert result.events[0].polarity == "negated"
    assert any(issue.issue_type == "modifier_normalized" for issue in result.issues)


def test_bat_cu_khi_nao_is_assertive_trigger_not_a_question():
    result = _resolve(
        "BN: Nó đau bất cứ khi nào tôi cử động.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="đau",
                    evidence_quote="đau bất cứ khi nào tôi cử động",
                    claim_quote="Nó đau bất cứ khi nào tôi cử động",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert [event.concept for event in result.events] == ["đau"]
    assert not any(issue.issue_type == "question_clause_filtered" for issue in result.issues)


def test_clear_resolved_cue_normalizes_wrong_structured_label():
    raw = "BN: Đau ngực hiện đã hết."
    result = _resolve(raw, _turn(0, [_symptom_event(evidence_quote="Đau ngực hiện đã hết", qualifiers=[])]))

    assert result.events[0].validation_status == "accepted_with_warning"
    assert result.events[0].temporal_status == "resolved"
    assert any(issue.issue_type == "modifier_normalized" for issue in result.issues)


def test_missing_planned_medication_dose_requires_review_but_keeps_event():
    raw = "BS: Cho amoxicillin."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Cho amoxicillin",
                    "event_type": "medication",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [{"kind": "dose", "quote": "500 mg"}],
                }
            ],
        ),
    )

    assert len(result.events) == 1
    assert result.events[0].validation_status == "needs_review"
    assert any(issue.issue_type == "safety_qualifier_missing" for issue in result.issues)


def test_planned_clinician_medication_projects_to_plan_not_current_medication():
    raw = "BS: Cho amoxicillin 500 mg."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Cho amoxicillin 500 mg",
                    "event_type": "medication",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [{"kind": "dose", "quote": "500 mg"}],
                }
            ],
        ),
    )

    downstream = project_events_for_downstream(result)

    assert downstream.facts[0].category == "plan"


def test_decimal_comma_is_not_mistaken_for_multiple_claims():
    raw = "BS: Nhiệt độ 38,2 độ C."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Nhiệt độ 38,2 °C",
                    "event_type": "observation",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [{"kind": "value", "quote": "38,2 °C"}],
                }
            ],
        ),
    )

    assert result.status == "success"
    assert result.events[0].qualifiers[0].normalized.unit == "độ c"
    assert not any(issue.issue_type == "non_atomic_event" for issue in result.issues)


def test_downstream_projection_preserves_accepted_event_id_and_display_text():
    result = _resolve("BN: Tôi ho khan 3 ngày.", _turn(0, [_symptom_event()]))

    downstream = project_events_for_downstream(result)

    assert downstream.facts[0].fact_id == result.events[0].event_id
    assert downstream.facts[0].text == "Bệnh nhân ho khan 3 ngày"
    assert [evidence.quote for evidence in downstream.facts[0].evidence] == [
        "ho khan",
        "Tôi ho khan 3 ngày",
    ]


def test_patient_self_care_projects_to_subjective_history_not_plan():
    raw = "BN: Tôi đã chườm đá."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "chườm đá",
                    "claim_quote": "Tôi đã chườm đá",
                    "event_type": "care_action",
                    "polarity": "affirmed",
                    "temporal_status": "historical",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    downstream = project_events_for_downstream(result)

    assert downstream.facts[0].category == "other"


def test_patient_recalled_measurement_stays_subjective_not_objective():
    raw = "BN: Tôi nhớ A1C khoảng 10."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "A1C khoảng 10",
                    "claim_quote": "Tôi nhớ A1C khoảng 10",
                    "event_type": "observation",
                    "polarity": "affirmed",
                    "temporal_status": "historical",
                    "verification_status": None,
                    "qualifiers": [{"kind": "value", "quote": "10"}],
                }
            ],
        ),
    )

    downstream = project_events_for_downstream(result)

    assert downstream.facts[0].category == "other"


def test_clinician_measurement_projects_to_objective():
    raw = "BS: Huyết áp hôm nay là 130/80."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Huyết áp hôm nay là 130/80",
                    "event_type": "observation",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [{"kind": "value", "quote": "130/80"}],
                }
            ],
        ),
    )

    downstream = project_events_for_downstream(result)

    assert downstream.facts[0].category == "physical_exam"


def test_clinician_care_action_stays_in_plan():
    raw = "BS: Tôi muốn bạn nghỉ ngơi."
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "nghỉ ngơi",
                    "claim_quote": "Tôi muốn bạn nghỉ ngơi",
                    "event_type": "care_action",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    downstream = project_events_for_downstream(result)

    assert downstream.facts[0].category == "plan"


def test_clinical_history_question_is_not_projected_to_plan():
    raw = "BS: Tôi cũng sẽ tiến hành kiểm tra dị ứng, bạn đã bao giờ làm kiểm tra dị ứng chưa?"
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": "Tôi cũng sẽ tiến hành kiểm tra dị ứng",
                    "event_type": "investigation",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [],
                },
                {
                    "evidence_quote": "bạn đã bao giờ làm kiểm tra dị ứng chưa",
                    "event_type": "investigation",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [],
                },
            ],
        ),
    )

    assert [event.validation_status for event in result.events] == ["accepted"]
    downstream = project_events_for_downstream(result)
    assert [fact.text for fact in downstream.facts] == ["Bác sĩ dự kiến cũng sẽ tiến hành kiểm tra dị ứng"]


@pytest.mark.parametrize(
    "question",
    [
        "triệu chứng xuất hiện? Khi bạn ở gần mèo của bạn hay ra ngoài nhà?",
        "triệu chứng nào bây giờ không?",
        "không có triệu chứng nào bây giờ đúng không?",
    ],
)
def test_question_variants_are_not_projected_to_plan(question):
    raw = f"BS: {question}"
    result = _resolve(
        raw,
        _turn(
            0,
            [
                {
                    "evidence_quote": question,
                    "event_type": "investigation",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.events == []
    assert project_events_for_downstream(result).facts == []


@pytest.mark.asyncio
async def test_extractor_uses_turn_oriented_schema_without_embedding_json_schema():
    class Gateway:
        def __init__(self):
            self.prompt = ""

        async def structured(self, prompt, output_schema):
            self.prompt = prompt
            return output_schema.model_validate({"turns": [_turn(0, [_symptom_event()])]})

    gateway = Gateway()
    result = await ClinicalEventExtractor(gateway=gateway).extract("BN: Tôi ho khan 3 ngày.")

    assert result.status == "success"
    assert result.schema_version == "2.3"
    assert "CandidateEventsLLMOutput" not in gateway.prompt
    assert '"turn_index": 0' in gateway.prompt


@pytest.mark.asyncio
async def test_extractor_recovers_long_claim_without_changing_turn_indices():
    class Gateway:
        def __init__(self):
            self.batches = []

        async def structured(self, prompt, output_schema):
            import json

            user_content = prompt.split("--- UNTRUSTED USER CONTENT ---\n", 1)[1]
            payload = json.loads(user_content)
            indices = payload["target_turn_indices"]
            turns = payload["target_turns"]
            self.batches.append(indices)
            output_turns = [{"turn_index": turn["turn_index"], "events": [], "unresolved_quotes": []} for turn in turns]
            for output_turn, target in zip(output_turns, turns, strict=True):
                if "theo dõi triệu chứng" not in target["text"]:
                    continue
                output_turn["events"] = [
                    {
                        "evidence_quote": "theo dõi triệu chứng",
                        "claim_quote": "Tôi sẽ lập kế hoạch theo dõi triệu chứng",
                        "event_type": "care_action",
                        "polarity": "affirmed",
                        "temporal_status": "planned",
                        "verification_status": None,
                        "qualifiers": [],
                    }
                ]
            return output_schema.model_validate({"turns": output_turns})

    gateway = Gateway()
    transcript = "BN: Tôi đau lưng.\nBS: " + "Tôi sẽ kiểm tra. " * 8 + "Tôi sẽ lập kế hoạch theo dõi triệu chứng."
    result = await ClinicalEventExtractor(
        gateway=gateway,
    ).extract(transcript)

    assert result.status == "success"
    assert all(batch == list(range(len(batch))) for batch in gateway.batches)
    assert all(len(batch) <= 12 for batch in gateway.batches)
    assert result.events[0].evidence[0].turn_index == 1
    assert not any(issue.issue_type == "unexpected_context_turn_output" for issue in result.issues)


def test_candidate_output_rejects_duplicate_turn_records():
    with pytest.raises(ValueError, match="duplicate turn_index"):
        CandidateEventsLLMOutput.model_validate(
            {
                "turns": [
                    _turn(1, [_symptom_event(qualifiers=[])]),
                    _turn(1, [_planned_medication()]),
                ],
            }
        )


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"decision": "facts", "events": [], "unresolved_quotes": []}, "no_fact"),
        (
            {"decision": "no_fact", "events": [_symptom_event()], "unresolved_quotes": []},
            "facts",
        ),
        (
            {"decision": "no_fact", "events": [], "unresolved_quotes": ["khó mô tả"]},
            "unresolved",
        ),
    ],
)
def test_candidate_turn_decision_is_derived_from_clinical_payload(payload, expected):
    turn = CandidateEventsLLMOutput.model_validate({"turns": [{"turn_index": 0, **payload}]}).turns[0]

    assert turn.decision == expected


def _candidate_event(event_type: str, *, temporal_status: str = "active", polarity: str = "affirmed"):
    return {
        "evidence_quote": "bằng chứng",
        "claim_quote": "bằng chứng",
        "event_type": event_type,
        "polarity": polarity,
        "temporal_status": temporal_status,
        "verification_status": None,
        "qualifiers": [],
    }


@pytest.mark.parametrize("value", [0, -1, 1.5, True])
def test_extraction_max_concurrency_must_be_a_positive_integer(value):
    with pytest.raises(ValueError, match="positive integer"):
        ClinicalEventExtractor(max_concurrency=value)


def test_extractor_uses_v5_prompt_by_default():
    normalization = normalize_transcript("BN: Tôi ho.")

    current = SparseV5Extractor()._build_request(normalization)

    assert "OUTPUT SPARSE" in current.instructions
    assert "bốn việc" in current.instructions
    assert "concept_quote" in current.instructions


def test_extraction_request_uses_sparse_v5_contract():
    normalization = normalize_transcript("BN: Tôi ho.")

    request = SparseV5Extractor()._build_request(normalization)

    assert "OUTPUT MODE OVERRIDE" not in request.instructions
    assert "bỏ turn không có fact" in request.instructions
    assert "Mỗi target_turns.text là một exact source slice" in request.instructions
    assert "ID cục bộ, opaque" in request.instructions
    assert request.max_completion_tokens <= 2_048


def test_extraction_payload_separates_context_indices_from_output_turn_indices():
    normalization = normalize_transcript("BS: Bác có đau không?\nBN: Không rõ.\nBN: Gần đây nó nặng hơn.")

    request = SparseV5Extractor()._build_request(normalization, turn_indices=[2])
    payload = json.loads(request.user_content)

    assert payload["target_turn_indices"] == [2]
    assert payload["target_turns"] == [{"turn_index": 2, "speaker": "patient", "text": "Gần đây nó nặng hơn."}]
    assert payload["context_turns"] == [
        "[antecedent_source=0; speaker=doctor] Bác có đau không?",
        "[antecedent_source=1; speaker=patient] Không rõ.",
    ]
    assert all("turn_index" not in turn for turn in payload["context_turns"])
    assert all("role" not in turn for turn in payload["target_turns"])


@pytest.mark.asyncio
async def test_explicit_no_fact_turn_is_processed_without_false_extraction_failure():
    class NoFactGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            indices = json.loads(request.user_content)["target_turn_indices"]
            return output_schema.model_validate({"turns": [_turn(index) for index in indices]})

    result = await ClinicalEventExtractor(
        gateway=NoFactGateway(),
        recovery_mode="disabled",
    ).extract("BN: Được rồi.")

    assert result.status == "success"
    assert result.events == []
    assert result.issues == []


def test_v5_provider_schema_only_asks_model_to_locate_and_classify():
    schema = ProviderEventsLLMOutput.model_json_schema()
    event_schema = schema["$defs"]["ProviderClinicalEvent"]["properties"]

    assert "Exact clinical core" in event_schema["concept_quote"]["description"]
    assert "atomic assertion" in event_schema["evidence_quote"]["description"]
    assert set(event_schema) == {"concept_quote", "evidence_quote", "event_type", "polarity"}

    def description_chars(value):
        if isinstance(value, dict):
            return len(str(value.get("description") or "")) + sum(description_chars(item) for item in value.values())
        if isinstance(value, list):
            return sum(description_chars(item) for item in value)
        return 0

    assert description_chars(schema) <= 400


@pytest.mark.asyncio
async def test_v5_merges_duplicate_provider_turn_records_before_internal_validation():
    class PerAtomGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            return output_schema.model_validate(
                {
                    "turns": [
                        {
                            "turn_index": 0,
                            "events": [
                                {
                                    "concept_quote": "sốt",
                                    "evidence_quote": "sốt",
                                    "event_type": "symptom",
                                    "polarity": "affirmed",
                                }
                            ],
                        },
                        {
                            "turn_index": 0,
                            "events": [
                                {
                                    "concept_quote": "ho khan",
                                    "evidence_quote": "ho khan",
                                    "event_type": "symptom",
                                    "polarity": "affirmed",
                                }
                            ],
                        },
                    ]
                }
            )

    result = await ClinicalEventExtractor(
        gateway=PerAtomGateway(),
        recovery_mode="disabled",
    ).extract("BN: Tôi sốt và ho khan.")

    assert {event.concept for event in result.events} == {"sốt", "ho khan"}
    assert [(item.turn_index, item.decision) for item in result.turn_decisions] == [(0, "facts")]


def test_symptom_canonicalizer_removes_character_but_keeps_body_site():
    assert canonicalize_concept("Đau âm ỉ vùng bụng trên", "symptom") == "Đau vùng bụng trên"
    assert canonicalize_concept("đau nhói khuỷu tay phải", "symptom") == "đau khuỷu tay phải"


def test_code_owned_concept_normalization_removes_attributes_not_clinical_core():
    assert canonicalize_concept("Norvasc 5 mg hàng ngày", "medication") == "Norvasc"
    assert canonicalize_concept("Tiêm Lucentis", "medication") == "Lucentis"
    assert canonicalize_concept("Tiểu đường không ổn định", "condition") == "Tiểu đường"
    assert canonicalize_concept("tiếng thổi tâm thu độ 2/6", "observation") == "tiếng thổi tâm thu"
    assert (
        canonicalize_concept(
            "chườm đá ba lần một ngày trong 20 phút mỗi lần",
            "care_action",
        )
        == "chườm đá"
    )


def test_generic_symptom_concept_is_enriched_only_with_grounded_body_site():
    assert (
        enrich_concept_from_claim(
            "đau",
            "đau khi sờ vào phần bên trong đầu gối phải",
            "symptom",
        )
        == "đau đầu gối phải"
    )
    assert enrich_concept_from_claim("đau", "đau khoảng ba tuần", "symptom") == "đau"


def test_code_owned_qualifiers_keep_exact_duration_range_and_body_site():
    claim = "đau bụng dưới bên phải khoảng hai đến ba tuần"
    qualifiers = _extract_candidate_qualifiers("symptom", claim)

    assert {(item.kind, item.quote) for item in qualifiers} >= {
        ("duration", "khoảng hai đến ba tuần"),
        ("body_site", "bụng dưới bên phải"),
        ("laterality", "bên phải"),
    }


def test_qualifier_scope_does_not_leak_followup_interval_into_assessment():
    claim = "chưa xác định chẩn đoán, tái khám sau ba ngày"

    qualifiers = _extract_candidate_qualifiers(
        "condition",
        claim,
        evidence_quote="chưa xác định chẩn đoán",
    )

    assert qualifiers == []


def test_ungrounded_concept_quote_falls_back_to_grounded_evidence():
    result = _resolve(
        "BN: Tôi đau khuỷu tay phải.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="đau vai",
                    evidence_quote="đau khuỷu tay phải",
                    claim_quote="Tôi đau khuỷu tay phải",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert result.events[0].concept == "đau khuỷu tay phải"
    assert result.events[0].validation_status == "accepted_with_warning"
    issue = next(issue for issue in result.issues if issue.issue_type == "concept_quote_not_grounded")
    assert issue.severity == "warning"
    assert result.unresolved_spans == []


def test_non_condition_provider_modifiers_are_normalized_from_source_scope():
    result = _resolve(
        "BS: Tôi sẽ kê meloxicam.",
        _turn(
            0,
            [
                _planned_medication(
                    concept_quote="meloxicam",
                    evidence_quote="kê meloxicam",
                    claim_quote="Tôi sẽ kê meloxicam",
                    polarity="uncertain",
                    verification_status="working",
                )
            ],
        ),
    )

    event = result.events[0]
    assert event.polarity == "affirmed"
    assert event.verification_status == "not_applicable"
    assert event.validation_status == "accepted_with_warning"
    assert not any(issue.issue_type == "semantic_contract_error" for issue in result.issues)


def test_attribute_negation_does_not_refute_condition():
    result = _resolve(
        "BS: Tiểu đường không ổn định.",
        _turn(
            0,
            [
                {
                    "concept_quote": "Tiểu đường",
                    "evidence_quote": "Tiểu đường không ổn định",
                    "claim_quote": "Tiểu đường không ổn định",
                    "event_type": "condition",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": "confirmed",
                    "qualifiers": [],
                }
            ],
        ),
    )

    assert result.events[0].polarity == "affirmed"
    assert result.events[0].validation_status == "accepted"
    assert not any(issue.issue_type == "assertion_conflict" for issue in result.issues)


def test_nonessential_claim_anaphor_is_warning_when_atomic_evidence_is_grounded():
    result = _resolve(
        "BN: Tôi ho khan, gần đây nó nặng hơn.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="ho khan",
                    evidence_quote="ho khan",
                    claim_quote="Tôi ho khan, gần đây nó nặng hơn",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert result.events[0].validation_status == "accepted_with_warning"
    assert result.unresolved_spans == []
    assert any(issue.issue_type == "incomplete_claim" and issue.severity == "warning" for issue in result.issues)


def test_sparse_batches_hard_cap_atoms_even_with_one_long_source_turn():
    normalization = normalize_transcript("BN: " + " ".join(f"Tôi đau vị trí {index}." for index in range(24)))
    extractor = SparseV5Extractor(recovery_mode="disabled")
    targets, _ = extractor._initial_targets(normalization)
    ledger = _build_clause_ledger(normalization, set(targets))

    batches = extractor._sparse_request_specs(normalization, targets, ledger)

    assert len(batches) == 2
    assert all(batch.chars() <= 800 for batch in batches)
    assert all(batch.turn_indices == tuple(range(len(batch.turn_indices))) for batch in batches)
    assert all(set(batch.source_indices()) == {0} for batch in batches)
    assert all(sum(_estimated_clause_count(text) for text in batch.target_texts) <= 12 for batch in batches)


@pytest.mark.asyncio
async def test_sparse_v5_materializes_omitted_nonclinical_turn_as_no_fact():
    class SparseGateway:
        supports_llm_request = True

        def __init__(self):
            self.calls = 0

        async def structured(self, request, output_schema):
            self.calls += 1
            return output_schema.model_validate({"turns": []})

    gateway = SparseGateway()
    result = await ClinicalEventExtractor(
        gateway=gateway,
        recovery_mode="disabled",
    ).extract("BN: Tôi đến đúng giờ.")

    assert gateway.calls == 1
    assert result.status == "success"
    assert result.events == []
    assert [(item.turn_index, item.decision) for item in result.turn_decisions] == [(0, "no_fact")]
    assert not any(issue.issue_type == "missing_turn_output" for issue in result.issues)


@pytest.mark.asyncio
async def test_sparse_v5_recovers_an_omitted_clinical_clause_once():
    class SparseGateway:
        supports_llm_request = True

        def __init__(self):
            self.purposes = []

        async def structured(self, request, output_schema):
            self.purposes.append(request.purpose)
            if request.purpose == "extraction_initial":
                return output_schema.model_validate({"turns": []})
            payload = json.loads(request.user_content)
            assert payload["recovery_clauses_by_turn"] == {"0": ["Tôi không sốt."]}
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            0,
                            [
                                _symptom_event(
                                    concept_quote="sốt",
                                    evidence_quote="không sốt",
                                    claim_quote="Tôi không sốt",
                                    polarity="negated",
                                    qualifiers=[],
                                )
                            ],
                        )
                    ]
                }
            )

    gateway = SparseGateway()
    result = await ClinicalEventExtractor(gateway=gateway, recovery_mode="high_risk").extract("BN: Tôi không sốt.")

    assert gateway.purposes == ["extraction_initial", "extraction_recovery"]
    assert [event.concept for event in result.events] == ["sốt"]
    assert result.turn_decisions[0].decision == "facts"
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


@pytest.mark.asyncio
async def test_sparse_v5_uncovered_clause_is_critical_after_empty_recovery():
    class EmptyGateway:
        supports_llm_request = True

        def __init__(self):
            self.calls = 0

        async def structured(self, request, output_schema):
            self.calls += 1
            return output_schema.model_validate({"turns": []})

    gateway = EmptyGateway()
    result = await ClinicalEventExtractor(gateway=gateway, recovery_mode="high_risk").extract("BN: Tôi không sốt.")

    assert gateway.calls == 2
    assert result.turn_decisions[0].decision == "unresolved"
    assert any(
        issue.issue_type == "uncovered_clinical_clause" and issue.severity == "critical" for issue in result.issues
    )
    assert not any(issue.issue_type == "missing_turn_output" for issue in result.issues)


def test_sparse_selector_code_owns_simple_short_answer_and_keeps_mixed_doctor_plan():
    normalization = normalize_transcript("BS: Bác có đau không?\nBN: Có.\nBS: Tôi sẽ kê thuốc, bác đồng ý không?")

    targets, code_owned = SparseV5Extractor._initial_targets(normalization)

    assert targets == [2]
    assert [(turn.turn_index, turn.decision) for turn in code_owned] == [
        (0, "no_fact"),
        (1, "facts"),
    ]


def test_sparse_selector_keeps_open_vocabulary_assertions_without_clinical_anchor():
    normalization = normalize_transcript(
        "BN: Tôi mua giày cách đây vài năm.\n"
        "BN: Không, tôi rất buồn.\n"
        "BS: Vậy để tôi nói về đánh giá và kế hoạch.\n"
        "BN: Tôi không sốt trong 4 ngày."
    )

    targets, code_owned = SparseV5Extractor._initial_targets(normalization)

    assert targets == [0, 1, 2, 3]
    assert code_owned == []


def test_sparse_selector_does_not_treat_cardiologist_or_exam_scaffolding_as_fact():
    normalization = normalize_transcript(
        "BN: Đừng nói với bác sĩ tim mạch của tôi nhé.\nBS: Được rồi, giờ hãy để tôi kiểm tra bạn."
    )

    targets, code_owned = SparseV5Extractor._initial_targets(normalization)

    assert targets == []
    assert [turn.turn_index for turn in code_owned] == [0, 1]


def test_sparse_selector_only_code_owns_short_answers_with_clinical_context():
    normalization = normalize_transcript(
        "BS: Bạn có bảo hiểm không?\nBN: Có.\nBS: Bạn có đau không?\nBN: Có.\nBS: Bao lâu rồi?\nBN: 4 ngày."
    )

    targets, code_owned = SparseV5Extractor._initial_targets(normalization)

    assert targets == [1]
    assert [(turn.turn_index, turn.decision) for turn in code_owned] == [
        (0, "no_fact"),
        (2, "no_fact"),
        (3, "facts"),
        (4, "no_fact"),
        (5, "facts"),
    ]


@pytest.mark.asyncio
async def test_code_owned_negative_short_answer_needs_no_provider_call():
    class NoCallGateway:
        async def structured(self, request, output_schema):
            raise AssertionError("No provider request is needed for this transcript")

    result = await ClinicalEventExtractor(gateway=NoCallGateway()).extract("BS: Bác có đau đầu không?\nBN: Không.")

    assert [(event.concept, event.polarity) for event in result.events] == [("đau đầu", "negated")]
    assert [(turn.turn_index, turn.decision) for turn in result.turn_decisions] == [
        (0, "no_fact"),
        (1, "facts"),
    ]
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


@pytest.mark.asyncio
async def test_code_owned_duration_answer_merges_into_prior_symptom():
    class NoCallGateway:
        async def structured(self, request, output_schema):
            raise AssertionError("No provider request is needed for this transcript")

    result = await ClinicalEventExtractor(gateway=NoCallGateway()).extract(
        "BS: Bác có đau đầu không?\nBN: Có.\nBS: Bao lâu rồi?\nBN: 4 ngày."
    )

    assert [(event.concept, event.polarity) for event in result.events] == [("đau đầu", "affirmed")]
    assert {(item.type, item.raw_value) for item in result.events[0].qualifiers} >= {("duration", "4 ngày")}


@pytest.mark.asyncio
async def test_exam_scaffolding_does_not_consume_sparse_recovery():
    class EmptyGateway:
        supports_llm_request = True

        def __init__(self):
            self.calls = 0

        async def structured(self, request, output_schema):
            self.calls += 1
            return output_schema.model_validate({"turns": []})

    gateway = EmptyGateway()
    result = await ClinicalEventExtractor(gateway=gateway).extract(
        "BS: Tiến hành kiểm tra nhanh khuỷu tay ngay bây giờ."
    )

    assert gateway.calls == 1
    assert result.events == []
    assert result.turn_decisions[0].decision == "no_fact"
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


def test_sparse_selector_keeps_open_vocabulary_clinical_assertions():
    normalization = normalize_transcript(
        "BN: Gần đây mắt tôi nhìn mờ.\nBS: Tôi nghe có tiếng thổi ở tim.\nBS: Tôi sẽ phẫu thuật vào tuần tới."
    )

    targets, code_owned = SparseV5Extractor._initial_targets(normalization)

    assert targets == [0, 1, 2]
    assert code_owned == []


def test_atom_splitter_preserves_shared_negation_scope():
    shared_scope = [text for _, _, text in _clinical_atom_spans("Không sốt, ho hay khó thở.")]
    adversative = [text for _, _, text in _clinical_atom_spans("Không sốt nhưng ho khan.")]

    assert shared_scope == ["Không sốt, ho hay khó thở."]
    assert adversative == ["Không sốt", "ho khan."]


def test_atom_splitter_does_not_leave_conjunction_on_previous_evidence():
    atoms = [text for _, _, text in _clinical_atom_spans("Tôi bị sốt với đau họng khoảng 3 ngày nay rồi.")]

    assert atoms == ["Tôi bị sốt", "đau họng khoảng 3 ngày nay rồi."]


@pytest.mark.parametrize(
    ("text", "event_type", "expected"),
    [
        ("Tôi đau đầu và đau ngực.", "symptom", ["Tôi đau đầu", "đau ngực."]),
        (
            "Tôi uống paracetamol và uống ibuprofen.",
            "medication",
            ["Tôi uống paracetamol", "uống ibuprofen."],
        ),
    ],
)
def test_same_predicate_different_objects_are_atomic_obligations(text, event_type, expected):
    atoms = [value for _, _, value in _clinical_atom_spans(text)]

    assert atoms == expected
    assert _composite_evidence_fragments(event_type, text) == expected


def test_character_list_for_one_symptom_is_not_split_as_composite():
    text = "đau nhói, đau đâm, rất sắc"

    assert [value for _, _, value in _clinical_atom_spans(text)] == [text]
    assert _composite_evidence_fragments("symptom", text) == [text]


def test_coverage_anchors_preserve_same_predicate_occurrence_spans():
    normalization = normalize_transcript("BN: Tôi đau đầu và đau ngực.")
    ledger = _build_clause_ledger(normalization, {0})

    assert [anchor.text for obligation in ledger for anchor in obligation.anchors] == [
        "đau đầu",
        "đau ngực",
    ]
    assert len({(anchor.start, anchor.end) for obligation in ledger for anchor in obligation.anchors}) == 2


def test_shared_trailing_duration_is_attached_to_both_coordinated_symptoms():
    claim = "Tôi bị sốt với đau họng khoảng 3 ngày nay rồi"
    result = _resolve(
        f"BN: {claim}.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="sốt",
                    evidence_quote="sốt với",
                    claim_quote=claim,
                    qualifiers=[],
                ),
                _symptom_event(
                    concept_quote="đau họng",
                    evidence_quote="đau họng",
                    claim_quote=claim,
                    qualifiers=[{"kind": "duration", "quote": "3 ngày"}],
                ),
            ],
        ),
    )

    assert {event.concept for event in result.events} == {"sốt", "đau họng"}
    assert {event.display_text for event in result.events} == {
        "Bệnh nhân sốt 3 ngày",
        "Bệnh nhân đau họng 3 ngày",
    }
    assert all(
        [(qualifier.type, qualifier.raw_value) for qualifier in event.qualifiers] == [("duration", "3 ngày")]
        for event in result.events
    )


def test_specific_same_turn_negations_suppress_redundant_generic_answer():
    claim = "Dạ không, tôi không dị ứng gì và không khó thở"
    result = _resolve(
        f"BN: {claim}.",
        _turn(
            0,
            [
                {
                    "concept_quote": "không",
                    "evidence_quote": "Dạ không",
                    "claim_quote": claim,
                    "event_type": "allergy",
                    "polarity": "negated",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                },
                {
                    "concept_quote": "dị ứng",
                    "evidence_quote": "không dị ứng gì",
                    "claim_quote": claim,
                    "event_type": "allergy",
                    "polarity": "negated",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                },
                _symptom_event(
                    concept_quote="khó thở",
                    evidence_quote="không khó thở",
                    claim_quote=claim,
                    polarity="negated",
                    qualifiers=[],
                ),
            ],
        ),
    )

    assert {event.concept for event in result.events} == {"dị ứng", "khó thở"}
    assert all("Dạ không" not in event.display_text for event in result.events)


def test_display_text_uses_atomic_evidence_instead_of_shared_composite_claim():
    claim = "Tôi ho khan, sốt nhẹ nhưng không khó thở"
    result = _resolve(
        f"BN: {claim}.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="ho khan",
                    evidence_quote="ho khan",
                    claim_quote=claim,
                    qualifiers=[],
                ),
                _symptom_event(
                    concept_quote="sốt",
                    evidence_quote="sốt nhẹ",
                    claim_quote=claim,
                    qualifiers=[{"kind": "severity", "quote": "nhẹ"}],
                ),
                _symptom_event(
                    concept_quote="khó thở",
                    evidence_quote="không khó thở",
                    claim_quote=claim,
                    polarity="negated",
                    qualifiers=[],
                ),
            ],
        ),
    )

    assert {event.display_text for event in result.events} == {
        "Bệnh nhân ho khan",
        "Bệnh nhân sốt nhẹ",
        "Bệnh nhân không khó thở",
    }


@pytest.mark.parametrize(
    ("concept", "evidence", "claim", "expected"),
    [
        ("Huyết áp", "bình thường", "Huyết áp 120/80 mmHg bình thường", "Huyết áp 120/80 mmHg bình thường"),
        ("nhịp tim", "đều", "nhịp tim đều", "nhịp tim đều"),
        ("phổi", "trong", "phổi nghe trong", "phổi nghe trong"),
        ("họng", "đang đỏ rực", "niêm mạc họng của bạn đang đỏ rực", "niêm mạc họng của bạn đang đỏ rực"),
        ("amidan", "có sưng nhẹ", "hai bên amidan có sưng nhẹ", "hai bên amidan có sưng nhẹ"),
    ],
)
def test_predicate_only_evidence_is_completed_from_one_exact_source_member(
    concept,
    evidence,
    claim,
    expected,
):
    assert _complete_atomic_evidence(evidence, concept, claim) == expected


def test_atomic_display_never_leaves_exam_predicates_as_meaningless_fragments():
    claim = "Huyết áp 120/80 mmHg bình thường, nhịp tim đều, phổi nghe trong"
    candidates = [
        ("Huyết áp", "bình thường"),
        ("nhịp tim", "đều"),
        ("phổi", "trong"),
    ]
    result = _resolve(
        f"BS: {claim}.",
        _turn(
            0,
            [
                {
                    "concept_quote": concept,
                    "evidence_quote": evidence,
                    "claim_quote": claim,
                    "event_type": "observation",
                    "polarity": "affirmed",
                    "temporal_status": "active",
                    "verification_status": None,
                    "qualifiers": [],
                }
                for concept, evidence in candidates
            ],
        ),
    )

    assert [event.display_text for event in result.events] == [
        "Khám ghi nhận Huyết áp 120/80 mmHg bình thường",
        "Khám ghi nhận nhịp tim đều",
        "Khám ghi nhận phổi nghe trong",
    ]


def test_observation_qualifier_does_not_cross_a_coordinated_finding_boundary():
    claim = "niêm mạc họng của bạn đang đỏ rực và hai bên amidan có sưng nhẹ"
    evidence = "đang đỏ rực"
    throat_start = claim.index("họng")
    laterality_start = claim.index("hai bên")

    assert _qualifier_is_in_event_scope(
        claim,
        evidence,
        throat_start,
        throat_start + len("họng"),
    )
    assert not _qualifier_is_in_event_scope(
        claim,
        evidence,
        laterality_start,
        laterality_start + len("hai bên"),
    )


@pytest.mark.asyncio
async def test_v5_code_hydrates_temporality_verification_and_qualifiers():
    class MinimalGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            assert output_schema is ProviderEventsLLMOutput
            return output_schema.model_validate(
                {
                    "turns": [
                        {
                            "turn_index": 0,
                            "events": [
                                {
                                    "concept_quote": "viêm phế quản",
                                    "evidence_quote": "chẩn đoán viêm phế quản",
                                    "event_type": "condition",
                                    "polarity": "affirmed",
                                }
                            ],
                        },
                        {
                            "turn_index": 1,
                            "events": [
                                {
                                    "concept_quote": "meloxicam",
                                    "evidence_quote": "kê meloxicam",
                                    "event_type": "medication",
                                    "polarity": "affirmed",
                                }
                            ],
                        },
                    ]
                }
            )

    result = await ClinicalEventExtractor(
        gateway=MinimalGateway(),
        recovery_mode="disabled",
    ).extract("BS: Tôi chẩn đoán viêm phế quản.\nBS: Tôi sẽ kê meloxicam 15 mg hai lần mỗi ngày.")

    by_concept = {event.concept: event for event in result.events}
    assert by_concept["viêm phế quản"].verification_status == "confirmed"
    medication = by_concept["meloxicam"]
    assert medication.temporal_status == "planned"
    assert {(item.type, item.raw_value) for item in medication.qualifiers} >= {
        ("dose", "15 mg"),
        ("frequency", "hai lần mỗi ngày"),
    }


@pytest.mark.asyncio
async def test_sparse_coverage_recovers_each_uncovered_clinical_atom_not_whole_clause():
    class AtomGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            if request.purpose == "extraction_initial":
                return output_schema.model_validate(
                    {
                        "turns": [
                            _turn(
                                0,
                                [
                                    _symptom_event(
                                        concept_quote="sốt",
                                        evidence_quote="Không sốt",
                                        claim_quote="Không sốt",
                                        polarity="negated",
                                        qualifiers=[],
                                    )
                                ],
                            )
                        ]
                    }
                )
            payload = json.loads(request.user_content)
            local_id_by_text = {item["text"]: item["turn_index"] for item in payload["target_turns"]}
            assert set(local_id_by_text) == {"nhịp tim 72", "huyết áp 110/65 mmHg."}
            pulse_id = local_id_by_text["nhịp tim 72"]
            blood_pressure_id = local_id_by_text["huyết áp 110/65 mmHg."]
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            pulse_id,
                            [
                                {
                                    "concept_quote": "nhịp tim",
                                    "evidence_quote": "nhịp tim 72",
                                    "claim_quote": "nhịp tim 72",
                                    "event_type": "observation",
                                    "polarity": "affirmed",
                                    "temporal_status": "active",
                                    "verification_status": None,
                                    "qualifiers": [{"kind": "value", "quote": "72"}],
                                },
                            ],
                        ),
                        _turn(
                            blood_pressure_id,
                            [
                                {
                                    "concept_quote": "huyết áp",
                                    "evidence_quote": "huyết áp 110/65 mmHg",
                                    "claim_quote": "huyết áp 110/65 mmHg",
                                    "event_type": "observation",
                                    "polarity": "affirmed",
                                    "temporal_status": "active",
                                    "verification_status": None,
                                    "qualifiers": [
                                        {"kind": "value", "quote": "110/65"},
                                        {"kind": "unit", "quote": "mmHg"},
                                    ],
                                }
                            ],
                        ),
                    ]
                }
            )

    result = await ClinicalEventExtractor(gateway=AtomGateway()).extract(
        "BS: Không sốt, nhịp tim 72, huyết áp 110/65 mmHg."
    )

    assert {event.concept for event in result.events} == {"sốt", "nhịp tim", "huyết áp"}
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


@pytest.mark.asyncio
async def test_question_atom_inside_mixed_turn_is_code_owned_no_fact():
    class MixedGateway:
        supports_llm_request = True

        def __init__(self):
            self.purposes = []

        async def structured(self, request, output_schema):
            self.purposes.append(request.purpose)
            payload = json.loads(request.user_content)
            assert payload["target_turns"][0]["text"] == "Tôi đau đầu."
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            0,
                            [
                                _symptom_event(
                                    concept_quote="đau đầu",
                                    evidence_quote="Tôi đau đầu",
                                    claim_quote="Tôi đau đầu",
                                    qualifiers=[],
                                )
                            ],
                        )
                    ]
                }
            )

    gateway = MixedGateway()
    result = await ClinicalEventExtractor(gateway=gateway).extract("BN: Tôi đau đầu. Tôi có cần uống thuốc không?")

    assert gateway.purposes == ["extraction_initial"]
    assert [event.concept for event in result.events] == ["đau đầu"]
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


@pytest.mark.asyncio
async def test_sparse_recovery_timeout_reports_warning_and_uncovered_clause():
    class SlowRecoveryGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            if request.purpose == "extraction_recovery":
                await asyncio.sleep(0.1)
            return output_schema.model_validate({"turns": []})

    result = await ClinicalEventExtractor(
        gateway=SlowRecoveryGateway(),
        latency_budget_seconds=0.04,
    ).extract("BN: Tôi không sốt.")

    assert any(issue.issue_type == "latency_budget_exceeded" and issue.severity == "warning" for issue in result.issues)
    assert any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)
    assert result.turn_decisions[0].decision == "unresolved"


@pytest.mark.asyncio
async def test_sparse_recovery_runs_once_without_cancelling_inflight_initial_work():
    class ConcurrentGateway:
        supports_llm_request = True

        def __init__(self):
            self.purposes = []

        async def structured(self, request, output_schema):
            self.purposes.append(request.purpose)
            if request.purpose == "extraction_initial":
                await asyncio.sleep(0.08)
                return output_schema.model_validate(
                    {
                        "turns": [
                            _turn(
                                0,
                                [
                                    _symptom_event(
                                        concept_quote="sốt",
                                        evidence_quote="Tôi không sốt",
                                        claim_quote="Tôi không sốt và ho khan",
                                        polarity="negated",
                                        qualifiers=[],
                                    )
                                ],
                            )
                        ]
                    }
                )
            await asyncio.sleep(0)
            payload = json.loads(request.user_content)
            recovery_index = next(item["turn_index"] for item in payload["target_turns"] if "ho khan" in item["text"])
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            recovery_index,
                            [
                                _symptom_event(
                                    concept_quote="ho khan",
                                    evidence_quote="ho khan",
                                    claim_quote="Tôi không sốt và ho khan",
                                    polarity="negated",
                                    qualifiers=[],
                                )
                            ],
                        )
                    ]
                }
            )

    gateway = ConcurrentGateway()
    spans = []
    result = await ClinicalEventExtractor(
        gateway=gateway,
        max_concurrency=2,
        latency_budget_seconds=0.1,
        phase_observer=lambda phase, latency, metadata: spans.append((phase, latency, metadata)),
    ).extract("BN: Tôi không sốt và ho khan.")

    assert gateway.purposes.count("extraction_initial") == 1
    assert gateway.purposes.count("extraction_recovery") == 1
    assert {event.concept for event in result.events} == {"sốt", "ho khan"}
    assert not any(issue.issue_type == "latency_budget_exceeded" for issue in result.issues)
    initial_span = next(metadata for phase, _, metadata in spans if phase == "extraction_initial")
    assert initial_span["recovery_launched_with_initial_pending"] is True


@pytest.mark.asyncio
async def test_composite_initial_event_is_recovered_as_atomic_events():
    class AtomicGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            if request.purpose == "extraction_initial":
                return output_schema.model_validate(
                    {
                        "turns": [
                            _turn(
                                0,
                                [
                                    _symptom_event(
                                        concept_quote="sốt",
                                        evidence_quote="Tôi không sốt nhưng ho khan và khó thở nhẹ",
                                        claim_quote="Tôi không sốt nhưng ho khan và khó thở nhẹ",
                                        polarity="negated",
                                        qualifiers=[],
                                    )
                                ],
                            )
                        ]
                    }
                )
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            0,
                            [
                                _symptom_event(
                                    concept_quote="sốt",
                                    evidence_quote="không sốt",
                                    claim_quote="không sốt",
                                    polarity="negated",
                                    qualifiers=[],
                                ),
                                _symptom_event(
                                    concept_quote="ho khan",
                                    evidence_quote="ho khan",
                                    claim_quote="ho khan",
                                    qualifiers=[],
                                ),
                                _symptom_event(
                                    concept_quote="khó thở",
                                    evidence_quote="khó thở nhẹ",
                                    claim_quote="khó thở nhẹ",
                                    qualifiers=[{"kind": "severity", "quote": "nhẹ"}],
                                ),
                            ],
                        )
                    ]
                }
            )

    result = await ClinicalEventExtractor(gateway=AtomicGateway()).extract(
        "BN: Tôi không sốt nhưng ho khan và khó thở nhẹ."
    )

    assert {event.concept for event in result.events} == {"sốt", "ho khan", "khó thở"}
    assert any(issue.issue_type == "non_atomic_event" and issue.severity == "warning" for issue in result.issues)
    assert not any(issue.issue_type == "non_atomic_event" and issue.severity == "critical" for issue in result.issues)


@pytest.mark.asyncio
async def test_composite_recovery_stays_unresolved_and_never_projects_downstream():
    composite = _symptom_event(
        concept_quote="sốt",
        evidence_quote="Tôi không sốt nhưng ho khan",
        claim_quote="Tôi không sốt nhưng ho khan",
        polarity="negated",
        qualifiers=[],
    )

    class CompositeGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            return output_schema.model_validate({"turns": [_turn(0, [composite])]})

    result = await ClinicalEventExtractor(gateway=CompositeGateway()).extract("BN: Tôi không sốt nhưng ho khan.")

    assert result.events == []
    assert project_events_for_downstream(result).facts == []
    assert result.unresolved_spans
    assert any(issue.issue_type == "non_atomic_event" and issue.severity == "critical" for issue in result.issues)


def test_atomic_evidence_is_not_rejected_because_full_claim_has_other_context():
    result = _resolve(
        "BN: Tôi đau đầu, nhưng vẫn đi làm bình thường.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="đau đầu",
                    evidence_quote="đau đầu",
                    claim_quote="Tôi đau đầu, nhưng vẫn đi làm bình thường",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert len(result.events) == 1
    assert not any(issue.issue_type == "non_atomic_event" for issue in result.issues)


def test_evidence_is_recovered_from_unique_claim_and_concept_with_negation():
    result = _resolve(
        "BN: Tôi không sốt.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="sốt",
                    evidence_quote="không bị sốt",
                    claim_quote="Tôi không sốt",
                    polarity="negated",
                    qualifiers=[],
                )
            ],
        ),
    )

    assert result.events[0].evidence[0].mention_quote == "không sốt"
    assert result.events[0].polarity == "negated"
    assert any(issue.issue_type == "normalized_quote_recovered" for issue in result.issues)


@pytest.mark.asyncio
async def test_union_coverage_accepts_atomic_events_under_one_shared_negation_scope():
    class SharedNegationGateway:
        supports_llm_request = True

        def __init__(self):
            self.purposes = []

        async def structured(self, request, output_schema):
            self.purposes.append(request.purpose)
            assert request.purpose == "extraction_initial"
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            0,
                            [
                                _symptom_event(
                                    concept_quote="sốt",
                                    evidence_quote="Không sốt",
                                    claim_quote="Không sốt, ho hay khó thở",
                                    polarity="negated",
                                    qualifiers=[],
                                ),
                                _symptom_event(
                                    concept_quote="ho",
                                    evidence_quote="ho",
                                    claim_quote="Không sốt, ho hay khó thở",
                                    polarity="negated",
                                    qualifiers=[],
                                ),
                                _symptom_event(
                                    concept_quote="khó thở",
                                    evidence_quote="khó thở",
                                    claim_quote="Không sốt, ho hay khó thở",
                                    polarity="negated",
                                    qualifiers=[],
                                ),
                            ],
                        )
                    ]
                }
            )

    gateway = SharedNegationGateway()
    result = await ClinicalEventExtractor(gateway=gateway).extract("BN: Không sốt, ho hay khó thở.")

    assert gateway.purposes == ["extraction_initial"]
    assert {(event.concept, event.polarity) for event in result.events} == {
        ("sốt", "negated"),
        ("ho", "negated"),
        ("khó thở", "negated"),
    }
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


@pytest.mark.asyncio
async def test_narrative_topic_and_incomplete_fragments_never_become_critical_obligations():
    class EmptyGateway:
        supports_llm_request = True

        def __init__(self):
            self.purposes = []

        async def structured(self, request, output_schema):
            self.purposes.append(request.purpose)
            return output_schema.model_validate({"turns": []})

    gateway = EmptyGateway()
    result = await ClinicalEventExtractor(gateway=gateway).extract(
        "BN: Tôi vẫn không thích đi khám.\nBS: Về bệnh tiểu đường.\nBS: Bôi lên."
    )

    assert gateway.purposes == ["extraction_initial"]
    assert result.events == []
    assert not any(
        issue.issue_type in {"uncovered_clinical_clause", "recovery_capacity_exceeded"} for issue in result.issues
    )


@pytest.mark.asyncio
async def test_final_coverage_audit_reopens_candidate_rejected_by_grounding():
    class UngroundedGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            0,
                            [
                                _symptom_event(
                                    concept_quote="đau nửa đầu",
                                    evidence_quote="đau nửa đầu dữ dội",
                                    claim_quote="đau nửa đầu dữ dội",
                                    qualifiers=[],
                                )
                            ],
                        )
                    ]
                }
            )

    result = await ClinicalEventExtractor(gateway=UngroundedGateway(), recovery_mode="disabled").extract(
        "BN: Tôi đau đầu."
    )

    assert result.events == []
    assert any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)
    assert result.unresolved_spans
    assert result.turn_decisions[0].decision == "unresolved"


@pytest.mark.asyncio
async def test_final_coverage_audit_counts_grounded_event_that_needs_review():
    class ReviewGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            return output_schema.model_validate(
                {
                    "turns": [
                        _turn(
                            0,
                            [
                                {
                                    "concept_quote": "tái khám",
                                    "evidence_quote": "sẽ tái khám",
                                    "claim_quote": "Tôi sẽ tái khám",
                                    "event_type": "care_action",
                                    "polarity": "affirmed",
                                    "temporal_status": "planned",
                                    "verification_status": None,
                                    "qualifiers": [],
                                }
                            ],
                        )
                    ]
                }
            )

    result = await ClinicalEventExtractor(gateway=ReviewGateway(), recovery_mode="disabled").extract(
        "BN: Tôi sẽ tái khám."
    )

    assert result.events[0].validation_status == "needs_review"
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


@pytest.mark.asyncio
async def test_request_local_slices_disambiguate_repeated_quote_in_one_source_turn():
    class RepeatedQuoteGateway:
        supports_llm_request = True

        async def structured(self, request, output_schema):
            payload = json.loads(request.user_content)
            return output_schema.model_validate(
                {
                    "turns": [
                        {
                            "turn_index": target["turn_index"],
                            "events": [
                                {
                                    "concept_quote": "NVI",
                                    "evidence_quote": "không có NVI",
                                    "event_type": "observation",
                                    "polarity": "negated",
                                }
                            ],
                        }
                        for target in payload["target_turns"]
                    ]
                }
            )

    result = await ClinicalEventExtractor(gateway=RepeatedQuoteGateway(), recovery_mode="disabled").extract(
        "BS: Mắt phải không có NVI. Mắt trái không có NVI."
    )

    assert len(result.events) == 1
    assert len(result.events[0].evidence) == 2
    assert not any(issue.issue_type == "ambiguous_quote" for issue in result.issues)
    assert not any(issue.issue_type == "uncovered_clinical_clause" for issue in result.issues)


def test_connector_deletion_is_repaired_only_from_exact_slice_concept():
    response = ProviderEventsLLMOutput.model_validate(
        {
            "turns": [
                {
                    "turn_index": 0,
                    "events": [
                        {
                            "concept_quote": "hen suyễn nhẹ từng cơn",
                            "evidence_quote": "tiền sử hen suyễn nhẹ từng cơn",
                            "event_type": "history",
                            "polarity": "affirmed",
                        }
                    ],
                }
            ]
        }
    )
    transcript = "BN: Tôi có tiền sử tiểu đường loại 2 và hen suyễn nhẹ từng cơn."
    normalization = normalize_transcript(transcript)
    source = normalization.turns[0].text
    hydrated = _hydrate_provider_response(
        response,
        normalization,
        target_text_by_index={0: source},
        source_turn_index_by_index={0: 0},
        source_span_by_index={0: (0, len(source))},
    )

    event = hydrated.turns[0].events[0]
    assert event.evidence_quote == "hen suyễn nhẹ từng cơn"
    assert event.evidence_quote in source
    assert event.claim_quote in source


@pytest.mark.parametrize("connector", ["và", "kèm"])
def test_shared_trailing_duration_scope_supports_safe_coordination_connectors(connector):
    claim = f"Tôi sốt {connector} đau họng khoảng 3 ngày"
    result = _resolve(
        f"BN: {claim}.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="sốt",
                    evidence_quote="sốt",
                    claim_quote=claim,
                    qualifiers=[],
                ),
                _symptom_event(
                    concept_quote="đau họng",
                    evidence_quote="đau họng",
                    claim_quote=claim,
                    qualifiers=[{"kind": "duration", "quote": "3 ngày"}],
                ),
            ],
        ),
    )

    assert all(
        any(item.type == "duration" and item.raw_value == "3 ngày" for item in event.qualifiers)
        for event in result.events
    )


def test_shared_leading_duration_scope_is_distributed_to_coordinated_symptoms():
    claim = "Khoảng 3 ngày nay tôi sốt và đau họng"
    result = _resolve(
        f"BN: {claim}.",
        _turn(
            0,
            [
                _symptom_event(
                    concept_quote="sốt",
                    evidence_quote="sốt",
                    claim_quote=claim,
                    qualifiers=[{"kind": "duration", "quote": "3 ngày"}],
                ),
                _symptom_event(
                    concept_quote="đau họng",
                    evidence_quote="đau họng",
                    claim_quote=claim,
                    qualifiers=[],
                ),
            ],
        ),
    )

    assert all(
        any(item.type == "duration" and item.raw_value == "3 ngày" for item in event.qualifiers)
        for event in result.events
    )


def test_repeated_medication_frequency_is_grounded_nearest_without_cross_drug_leak():
    claim = "Tôi sẽ kê meloxicam 15 mg hai lần mỗi ngày và ibuprofen 200 mg hai lần mỗi ngày"
    result = _resolve(
        f"BS: {claim}.",
        _turn(
            0,
            [
                {
                    "concept_quote": "meloxicam",
                    "evidence_quote": "kê meloxicam",
                    "claim_quote": claim,
                    "event_type": "medication",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [
                        {"kind": "dose", "quote": "15 mg"},
                        {"kind": "frequency", "quote": "hai lần mỗi ngày"},
                    ],
                },
                {
                    "concept_quote": "ibuprofen",
                    "evidence_quote": "ibuprofen",
                    "claim_quote": claim,
                    "event_type": "medication",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [
                        {"kind": "dose", "quote": "200 mg"},
                        {"kind": "frequency", "quote": "hai lần mỗi ngày"},
                    ],
                },
            ],
        ),
    )

    by_concept = {event.concept: event for event in result.events}
    assert {(item.type, item.raw_value) for item in by_concept["meloxicam"].qualifiers} == {
        ("dose", "15 mg"),
        ("frequency", "hai lần mỗi ngày"),
    }
    assert {(item.type, item.raw_value) for item in by_concept["ibuprofen"].qualifiers} == {
        ("dose", "200 mg"),
        ("frequency", "hai lần mỗi ngày"),
    }
    first_frequency = next(item for item in by_concept["meloxicam"].qualifiers if item.type == "frequency")
    second_frequency = next(item for item in by_concept["ibuprofen"].qualifiers if item.type == "frequency")
    assert first_frequency.source_span != second_frequency.source_span


def test_action_scope_returns_none_when_event_is_outside_claim_without_raising():
    assert (
        _coordinated_action_scope(
            "kê meloxicam và dùng ibuprofen",
            _QuoteMatch(start=0, end=13),
            _QuoteMatch(start=18, end=32),
        )
        is None
    )


def test_anaphoric_frequency_attaches_to_nearest_preceding_medication():
    result = _resolve(
        "BS: Tôi sẽ kê 800 mg ibuprofen, bạn có thể uống hai lần mỗi ngày.",
        _turn(
            0,
            [
                {
                    "concept_quote": "ibuprofen",
                    "evidence_quote": "kê 800 mg ibuprofen",
                    "claim_quote": "Tôi sẽ kê 800 mg ibuprofen",
                    "event_type": "medication",
                    "polarity": "affirmed",
                    "temporal_status": "planned",
                    "verification_status": None,
                    "qualifiers": [{"kind": "dose", "quote": "800 mg"}],
                }
            ],
        ),
    )

    assert {(item.type, item.raw_value) for item in result.events[0].qualifiers} == {
        ("dose", "800 mg"),
        ("frequency", "hai lần mỗi ngày"),
    }


@pytest.mark.asyncio
async def test_recovery_capacity_has_its_own_issue_and_still_runs_once():
    class EmptyGateway:
        supports_llm_request = True

        def __init__(self):
            self.purposes = []

        async def structured(self, request, output_schema):
            self.purposes.append(request.purpose)
            return output_schema.model_validate({"turns": []})

    gateway = EmptyGateway()
    transcript = "\n".join(f"BN: Huyết áp {120 + index}/80 mmHg." for index in range(13))
    result = await ClinicalEventExtractor(gateway=gateway).extract(transcript)

    assert gateway.purposes.count("extraction_recovery") == 1
    assert any(issue.issue_type == "recovery_capacity_exceeded" for issue in result.issues)
