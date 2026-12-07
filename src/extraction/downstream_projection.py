from __future__ import annotations

from src.extraction.event_models import ClinicalEvent, ClinicalEventsOutput
from src.extraction.models import ClinicalFact, ClinicalFactsOutput, FactEvidence
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE, ReviewProfile, event_review_severity

FACT_CATEGORY_TO_SOAP_SECTION = {
    "chief_complaint": "subjective",
    "symptom": "subjective",
    "duration": "subjective",
    "past_medical_history": "subjective",
    "medication": "subjective",
    "allergy": "subjective",
    "social_history": "subjective",
    "other": "subjective",
    "vital_sign": "objective",
    "physical_exam": "objective",
    "lab_result": "objective",
    "assessment": "assessment",
    "investigation": "plan",
    "plan": "plan",
}

_VERIFICATION_TO_ASSESSMENT = {
    "confirmed": "confirmed_diagnosis",
    "working": "working_diagnosis",
    "differential": "differential",
    "undifferentiated": "undifferentiated",
}
_POLARITY_TO_ASSERTION = {
    "affirmed": "present",
    "negated": "negated",
    "uncertain": "uncertain",
    "unknown": "unknown",
}
_TEMPORAL_TO_FACT = {
    "active": "current",
    "historical": "past",
    "resolved": "resolved",
    "planned": "planned",
    "unknown": "unknown",
}


def project_events_for_downstream(
    events_output: ClinicalEventsOutput,
    *,
    profile: ReviewProfile = DEFAULT_REVIEW_PROFILE,
) -> ClinicalFactsOutput:
    """Project accepted clinical events into the stable SOAP/ICD input view.

    The review profile only changes which reviewable events stay withheld; the
    fact contract itself is identical for both profiles.
    """

    issues_by_event = {
        event.event_id: [issue for issue in events_output.issues if issue.event_id == event.event_id]
        for event in events_output.events
    }
    facts = [
        _event_to_fact(
            event,
            review_issue_types=[issue.issue_type for issue in issues_by_event[event.event_id]],
        )
        for event in events_output.events
        if event.validation_status != "needs_review"
        or event_review_severity(event, issues_by_event[event.event_id], profile=profile) == "warning"
    ]
    return ClinicalFactsOutput(facts=facts, status=events_output.status)


def _event_to_fact(event: ClinicalEvent, *, review_issue_types: list[str] | None = None) -> ClinicalFact:
    category = _downstream_category(event)
    assessment_type = None
    if category == "assessment" and event.polarity in {"affirmed", "uncertain"}:
        assessment_type = _VERIFICATION_TO_ASSESSMENT.get(event.verification_status)
        if assessment_type is None:
            assessment_type = "working_diagnosis" if event.polarity == "uncertain" else "confirmed_diagnosis"
    return ClinicalFact(
        fact_id=event.event_id,
        category=category,
        concept=event.concept,
        text=event.display_text,
        assertion=_POLARITY_TO_ASSERTION[event.polarity],
        temporality=_TEMPORAL_TO_FACT[event.temporal_status],
        source_speaker=event.source_speaker,
        assessment_type=assessment_type,
        evidence=_project_evidence(event),
        review_status="warning_review" if event.validation_status == "needs_review" else "accepted",
        review_issue_types=review_issue_types or [],
        surface_locked=any(
            qualifier.normalization_status == "success"
            and qualifier.type in {"dose", "value", "duration", "followup_interval", "frequency"}
            for qualifier in event.qualifiers
        ),
    )


def _project_evidence(event: ClinicalEvent) -> list[FactEvidence]:
    projected: list[FactEvidence] = []
    seen: set[tuple[int, int | None, int | None, str]] = set()
    for evidence in event.evidence:
        candidates = [(evidence.mention_quote, evidence.mention_span)]
        if evidence.mention_quote != evidence.context_quote or evidence.mention_span != evidence.context_span:
            candidates.append((evidence.context_quote, evidence.context_span))
        for quote, span in candidates:
            key = (
                evidence.turn_index,
                span.start if span else None,
                span.end if span else None,
                evidence.review_key or "",
            )
            if key in seen:
                continue
            seen.add(key)
            projected.append(
                FactEvidence(
                    turn_index=evidence.turn_index,
                    quote=quote,
                    source_span=span,
                    provenance=evidence.evidence_type,
                    review_key=evidence.review_key,
                )
            )
    return projected


def _downstream_category(event: ClinicalEvent) -> str:
    if event.event_type == "condition" and event.documentation_context == "clinician_assessment":
        return "assessment"
    if event.event_type == "condition":
        return "past_medical_history"
    if event.event_type == "symptom":
        if event.documentation_context == "clinician_observation":
            return "physical_exam"
        return "symptom"
    if event.event_type == "observation":
        # Objective is reserved for clinician-observed or record-backed data.
        # A value merely recalled by the patient remains subjective history.
        if event.documentation_context == "clinician_observation":
            return "physical_exam"
        return "other"
    if event.event_type == "medication" and event.documentation_context == "clinician_plan":
        return "plan"
    if event.event_type == "medication":
        return "medication"
    if event.event_type == "allergy":
        return "allergy"
    if event.event_type == "investigation":
        return "investigation" if event.documentation_context == "clinician_plan" else "other"
    if event.event_type == "care_action":
        # Patient-reported self-care that already happened (for example,
        # icing or taking a hot bath) belongs to the history, not the
        # clinician's treatment plan.
        if event.documentation_context == "clinician_plan":
            return "plan"
        return "other"
    if event.event_type == "history":
        return "past_medical_history"
    if event.event_type == "patient_belief":
        return "other"
    return "other"


def event_to_soap_section(event: ClinicalEvent) -> str:
    """Route a canonical event with the same mapping used by its fact projection."""

    return FACT_CATEGORY_TO_SOAP_SECTION[_downstream_category(event)]


__all__ = [
    "FACT_CATEGORY_TO_SOAP_SECTION",
    "event_to_soap_section",
    "project_events_for_downstream",
]
