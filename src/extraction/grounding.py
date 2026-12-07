from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from src.extraction.concepts import canonicalize_concept, enrich_concept_from_claim
from src.extraction.event_models import (
    CandidateAntecedent,
    CandidateClinicalEvent,
    CandidateEventsLLMOutput,
    ClinicalEvent,
    ClinicalEventsOutput,
    ClinicalQualifier,
    ClinicalTurnDecision,
    DocumentationContext,
    EventEvidence,
    EventExtractionIssue,
    ReviewCandidate,
    UnresolvedClinicalSpan,
)
from src.extraction.models import SourceSpan
from src.extraction.modifiers import extract_clinical_modifiers
from src.extraction.qualifiers import (
    NOT_DECIMAL_SEPARATOR,
    normalize_qualifier,
    qualifier_surface_is_valid,
    qualifier_type_is_allowed,
)
from src.transcript import TranscriptNormalizationResult

_MAX_CONTEXT_TURNS = 4
_UNDIFFERENTIATED_ASSESSMENT_RE = re.compile(
    r"\b(?:chưa xác định|chưa rõ|không rõ)(?:\s+(?:được\s+)?chẩn đoán)?\b",
    re.IGNORECASE,
)
_EXPLICIT_DIFFERENTIAL_RE = re.compile(
    r"\b(?:chẩn đoán phân biệt|phân biệt với|cần loại trừ|phải loại trừ|"
    r"chưa loại trừ|không loại trừ|rule out|cannot exclude|differential)\b|"
    r"\b(?:hoặc|hay|versus|vs\.?)\b",
    re.IGNORECASE,
)
_ANAPHOR_RE = re.compile(
    r"\b(?:chúng nó|tình trạng đó|điều đó|cái đó|cái này|việc đó|"
    r"chuyện đó|vấn đề đó|chỗ đó|ở đó|chúng(?!\s+(?:ta|tôi|mình))|nó)\b|"
    r"\b(?:đó|đây)\b",
    flags=re.IGNORECASE,
)
_SAFE_DEICTIC_PREFIX_RE = re.compile(
    r"(?:\b(?:trước|cách|gần|sau|từ|lúc|hôm|khi|ở|ngay|tại|đến)\s+|"
    r"\b(?:thời điểm|kể từ|vào lúc|cơn đau|vai|đầu gối|mắt cá chân|vết thương|"
    r"vết loét|khu vực|chẩn đoán|thuốc|xét nghiệm|nốt|áp lực|triệu chứng)\s+)$",
    flags=re.IGNORECASE,
)
_ANTECEDENT_MODIFIER_RE = re.compile(
    r"\b(?:không|chưa|chẳng|có thể|nghi|chưa rõ|sẽ|dự kiến|đã khỏi|đã hết|"
    r"trước đây|đã từng|đang|hiện tại|hôm nay)\b|\d",
    flags=re.IGNORECASE,
)
_CLINICAL_OBJECT_PATTERNS = tuple(
    re.compile(pattern, flags=re.IGNORECASE)
    for pattern in (
        r"\bvết\s+loét(?:\s+(?:ở|tại)\s+)?(?:bàn\s+)?(?:chân|tay)?(?:\s+(?:phải|trái))?\b",
        r"\bvết\s+thương(?:\s+(?:ở|tại)\s+)?(?:bàn\s+)?(?:chân|tay|vai|đầu\s+gối)?(?:\s+(?:phải|trái))?\b",
        r"\b(?:cơn\s+đau(?:\s+(?:đó|này|lưng|ngực|bụng|đầu|chân|tay|vai|đầu\s+gối))?|"
        r"đau\s+(?:lưng|ngực|bụng|đầu|chân|tay|vai|đầu\s+gối))(?:\s+(?:phải|trái|kiểu\s+này))?\b",
        r"\bđầu\s+gối(?:\s+(?:bên\s+)?(?:phải|trái))?\b",
        r"\bmắt\s+cá\s+chân(?:\s+(?:bên\s+)?(?:phải|trái))?\b",
        r"\bbàn\s+chân(?:\s+(?:bên\s+)?(?:phải|trái))?\b",
        r"\b(?:lưng(?:\s+dưới)?|vai)(?:\s+(?:bên\s+)?(?:phải|trái))?\b",
        r"\b(?:vết\s+phồng\s+rộp|vết\s+bầm|chấn\s+thương)(?:\s+(?:ở|tại)\s+)?"
        r"(?:mắt\s+cá\s+chân|đầu\s+gối|lưng|vai)?(?:\s+(?:phải|trái))?\b",
        r"\b(?:một\s+số|các|loại)?\s*(?:thuốc|kháng\s+sinh)\b",
        r"\b(?:máy\s+xông\s+khí|bình\s+hít|thuốc\s+hít)\b",
        r"\b(?:triệu\s+chứng|phát\s+ban|phù\s+mạch|cơn\s+hen|đường\s+huyết|huyết\s+áp)\b",
        r"\bđường\s+của\s+tôi\b",
        r"\b(?:mắt|hơi\s+thở|vết\s+loét|vết\s+thương|cơn\s+đau|chấn\s+thương)"
        r"(?:\s+của\s+tôi)?\b",
    )
)
_COREFERENCE_PREDICATE_RE = re.compile(
    r"(?:\b(?:có|bị|đỏ|sưng|đau|nhói|chảy|lành|hết|đỡ|cải thiện|kích thích)\b|"
    r"\b(?:ở|lan|đi xuống|tồi tệ|khó chịu|ổn định|tốt hơn|làm cho|trở nên|bắt đầu|"
    r"không thể|không còn|đã có|đã hết|là\s+\d+)\b)",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class _QuoteMatch:
    start: int
    end: int
    recovered: bool = False


@dataclass(frozen=True)
class _GroundedClaim:
    text: str
    evidence: tuple[EventEvidence, ...]
    resolution: str
    requires_review: bool
    issues: tuple[EventExtractionIssue, ...]


_GENERIC_NEGATIVE_ANSWER_RE = re.compile(
    r"^(?:(?:dạ|vâng|ừm|ờ)\s+)?(?:không|chưa)[.! ]*$",
    re.IGNORECASE,
)
_DANGLING_CONJUNCTION_RE = re.compile(
    r"(?:[,;:]?\s+)(?:với|và|hay|kèm|nhưng|còn)\s*$",
    re.IGNORECASE,
)


def _suppress_redundant_generic_answers(
    candidates: Sequence[CandidateClinicalEvent],
) -> list[CandidateClinicalEvent]:
    """Drop a generic denial only when explicit same-turn denials supersede it."""

    specific_negations = [
        candidate
        for candidate in candidates
        if candidate.polarity == "negated"
        and _GENERIC_NEGATIVE_ANSWER_RE.fullmatch(candidate.evidence_quote.strip()) is None
    ]
    if not specific_negations:
        return list(candidates)
    return [
        candidate
        for candidate in candidates
        if not (
            candidate.polarity == "negated"
            and _GENERIC_NEGATIVE_ANSWER_RE.fullmatch(candidate.evidence_quote.strip())
            and (
                len(specific_negations) >= 2
                or any(item.event_type == candidate.event_type for item in specific_negations)
            )
        )
    ]


def _trim_candidate_dangling_conjunction(candidate: CandidateClinicalEvent) -> CandidateClinicalEvent:
    evidence = _DANGLING_CONJUNCTION_RE.sub("", candidate.evidence_quote.strip()).rstrip(" ,;:")
    if not evidence or evidence == candidate.evidence_quote:
        return candidate
    return candidate.model_copy(update={"evidence_quote": evidence})


def resolve_and_ground_clinical_events(
    candidate_output: CandidateEventsLLMOutput | None,
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
    *,
    llm_error_message: str | None = None,
    initial_issues: Sequence[EventExtractionIssue] = (),
    suppress_missing_turns: set[int] | None = None,
) -> ClinicalEventsOutput:
    """Ground turn-oriented clinical events without fuzzy semantic matching."""

    if candidate_output is None:
        return ClinicalEventsOutput(
            status="failed",
            issues=[
                EventExtractionIssue(
                    issue_type="llm_error" if llm_error_message else "structured_output_error",
                    severity="critical",
                    message=llm_error_message or "Không thể phân tích candidate event từ LLM.",
                )
            ],
        )

    source_id = _source_id(raw_transcript)
    events: list[ClinicalEvent] = []
    review_candidates: list[ReviewCandidate] = []
    unresolved_spans: list[UnresolvedClinicalSpan] = []
    issues: list[EventExtractionIssue] = list(initial_issues)
    seen_ids: set[str] = set()
    seen_review_ids: set[str] = set()
    seen_turns: set[int] = set()
    grounded_fact_turns: set[int] = set()
    unresolved_turns: set[int] = set()
    event_index = 0

    for turn_output in candidate_output.turns:
        turn_index = turn_output.turn_index
        seen_turns.add(turn_index)
        if turn_index >= len(normalization.turns):
            issues.append(
                _issue(
                    event_index=None,
                    turn_index=turn_index,
                    issue_type="invalid_turn_id",
                    message="LLM trả turn_index không tồn tại trong transcript.",
                )
            )
            continue

        for unresolved_quote in turn_output.unresolved_quotes:
            unresolved_turns.add(turn_index)
            unresolved, unresolved_issue = _ground_unresolved_quote(
                unresolved_quote,
                turn_index,
                source_id,
                raw_transcript,
                normalization,
            )
            if unresolved is not None:
                unresolved_spans.append(unresolved)
            issues.append(unresolved_issue)

        for candidate in _suppress_redundant_generic_answers(turn_output.events):
            event, review_candidate, candidate_unresolved, candidate_issues = _ground_candidate(
                candidate,
                event_index,
                turn_index,
                source_id,
                raw_transcript,
                normalization,
            )
            issues.extend(candidate_issues)
            if review_candidate is not None:
                unresolved_turns.add(turn_index)
                if review_candidate.review_id in seen_review_ids:
                    issues.append(
                        _issue(
                            event_index=event_index,
                            turn_index=turn_index,
                            raw_quote=candidate.evidence_quote,
                            issue_type="duplicate_event",
                            critical=False,
                            message="Candidate review trùng evidence và semantics với candidate đã nhận.",
                        )
                    )
                else:
                    seen_review_ids.add(review_candidate.review_id)
                    review_candidates.append(review_candidate)
            if candidate_unresolved is not None:
                unresolved_turns.add(candidate_unresolved.turn_index)
                unresolved_spans.append(candidate_unresolved)
            if event is not None:
                grounded_turn_index = event.evidence[0].turn_index
                if event.validation_status == "needs_review":
                    unresolved_turns.add(grounded_turn_index)
                else:
                    grounded_fact_turns.add(grounded_turn_index)
                if event.event_id in seen_ids:
                    issues.append(
                        _issue(
                            event_index=event_index,
                            turn_index=turn_index,
                            event_id=event.event_id,
                            raw_quote=candidate.evidence_quote,
                            issue_type="duplicate_event",
                            critical=False,
                            message="Candidate trùng evidence và semantics với event đã nhận.",
                        )
                    )
                else:
                    seen_ids.add(event.event_id)
                    events.append(event)
            event_index += 1

    ignored_missing_turns = suppress_missing_turns or set()
    for missing_turn in sorted(set(range(len(normalization.turns))) - seen_turns - ignored_missing_turns):
        issues.append(
            _issue(
                event_index=None,
                turn_index=missing_turn,
                issue_type="missing_turn_output",
                message="LLM không trả coverage record cho lượt nói này.",
            )
        )

    events = _resolve_shared_qualifier_scope(events, raw_transcript)
    events, duplicate_issues = _merge_duplicate_events(events)
    issues.extend(duplicate_issues)
    events.sort(key=_event_sort_key)
    unresolved_spans.sort(key=lambda item: (item.turn_index, item.source_span.start))
    candidate_count = sum(len(turn.events) for turn in candidate_output.turns)
    if candidate_count and not events and not unresolved_spans and not review_candidates:
        status = "failed"
    elif issues or review_candidates or any(event.validation_status == "needs_review" for event in events):
        status = "degraded"
    else:
        status = "success"
    return ClinicalEventsOutput(
        events=events,
        turn_decisions=[
            ClinicalTurnDecision(
                turn_index=turn.turn_index,
                decision=(
                    "facts"
                    if turn.turn_index in grounded_fact_turns
                    else "unresolved"
                    if turn.turn_index in unresolved_turns
                    else "no_fact"
                ),
            )
            for turn in candidate_output.turns
            if turn.turn_index < len(normalization.turns)
        ],
        review_candidates=review_candidates,
        unresolved_spans=unresolved_spans,
        status=status,
        issues=issues,
    )


def _ground_candidate(
    candidate: CandidateClinicalEvent,
    event_index: int,
    turn_index: int,
    source_id: str,
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
) -> tuple[
    ClinicalEvent | None,
    ReviewCandidate | None,
    UnresolvedClinicalSpan | None,
    list[EventExtractionIssue],
]:
    candidate = _trim_candidate_dangling_conjunction(candidate)
    declared_turn_index = turn_index
    turn = normalization.turns[turn_index]
    assertive_clause = _assertive_clause_from_mixed_quote(candidate.claim_quote)
    question_clause_filtered = assertive_clause is not None
    if assertive_clause == "":
        return (
            None,
            None,
            None,
            [
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    raw_quote=candidate.claim_quote,
                    issue_type="question_clause_filtered",
                    critical=False,
                    message=(
                        "Câu hỏi khai thác hoặc hướng dẫn khám chỉ được giữ làm antecedent, không tạo clinical event."
                    ),
                )
            ],
        )
    if assertive_clause is not None:
        evidence_clause = (
            assertive_clause
            if assertive_clause.casefold() in candidate.evidence_quote.casefold()
            else candidate.evidence_quote
        )
        candidate = candidate.model_copy(update={"claim_quote": assertive_clause, "evidence_quote": evidence_clause})
    quote_match = _safe_quote_match(candidate.evidence_quote, turn.text)
    if quote_match == "ambiguous_quote":
        # A minimal evidence token (for example a drug name) may legitimately
        # occur more than once in one long ACI turn. A unique, verbatim
        # claim_quote safely identifies which occurrence the model selected.
        claim_anchor = _safe_quote_match(candidate.claim_quote, turn.text)
        if isinstance(claim_anchor, _QuoteMatch):
            within_claim = _safe_quote_match(
                candidate.evidence_quote,
                turn.text[claim_anchor.start : claim_anchor.end],
            )
            if isinstance(within_claim, _QuoteMatch):
                quote_match = _QuoteMatch(
                    start=claim_anchor.start + within_claim.start,
                    end=claim_anchor.start + within_claim.end,
                    recovered=True,
                )
    if isinstance(quote_match, str):
        evidence_recovery = _recover_evidence_from_claim(candidate, turn.text)
        if evidence_recovery is not None:
            recovered_quote, quote_match = evidence_recovery
            candidate = candidate.model_copy(update={"evidence_quote": recovered_quote})
    turn_index_recovered = False
    if quote_match == "quote_not_found":
        recovered = _recover_candidate_turn(candidate, declared_turn_index, normalization)
        if recovered is not None:
            turn_index, quote_match = recovered
            turn = normalization.turns[turn_index]
            turn_index_recovered = True
    candidate, patient_condition_reclassified = _normalize_patient_condition(
        candidate,
        turn_index,
        normalization,
    )
    candidate, normalized_modifiers = _normalize_explicit_source_modifiers(
        candidate,
        turn.speaker,
    )
    if turn.speaker == "doctor" and candidate.event_type == "condition" and candidate.verification_status is None:
        verification = derive_condition_verification_status(candidate.polarity, candidate.claim_quote)
        candidate = candidate.model_copy(update={"verification_status": verification})
        normalized_modifiers = (*normalized_modifiers, f"verification_status:null->{verification}")
    if isinstance(quote_match, str):
        alignment = "ambiguous" if quote_match == "ambiguous_quote" else "not_grounded"
        review_candidate = _review_candidate(candidate, turn_index, alignment)
        return (
            None,
            review_candidate,
            None,
            [
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    raw_quote=candidate.evidence_quote,
                    issue_type=quote_match,
                    message=(
                        "Candidate được giữ trong review queue vì evidence_quote không thể "
                        "ground an toàn và duy nhất trong đúng lượt nói."
                    ),
                )
            ],
        )

    normalized_event_start = turn.normalized_start + quote_match.start
    normalized_event_end = turn.normalized_start + quote_match.end
    raw_event_start, raw_event_end = normalization.map_span_to_original(
        normalized_event_start,
        normalized_event_end,
    )
    if not _valid_span(raw_event_start, raw_event_end, raw_transcript):
        review_candidate = _review_candidate(candidate, turn_index, "not_grounded")
        return (
            None,
            review_candidate,
            None,
            [
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    raw_quote=candidate.evidence_quote,
                    issue_type="quote_not_found",
                    message="Không map được evidence về raw source.",
                )
            ],
        )

    short_answer = _looks_context_dependent_answer(candidate.evidence_quote) and _looks_context_dependent_answer(
        candidate.claim_quote
    )
    short_antecedent_inferred = False
    if short_answer:
        inferred_short_antecedent = _infer_short_answer_antecedent(
            candidate,
            turn_index=turn_index,
            normalization=normalization,
        )
        if inferred_short_antecedent is not None:
            short_antecedent_inferred = candidate.antecedent != inferred_short_antecedent
            candidate = candidate.model_copy(update={"antecedent": inferred_short_antecedent})
        else:
            candidate = candidate.model_copy(update={"antecedent": None})
    if short_answer and not _short_answer_can_resolve(candidate, turn_index, normalization):
        unresolved = UnresolvedClinicalSpan(
            source_id=source_id,
            turn_index=turn_index,
            quote=raw_transcript[raw_event_start:raw_event_end],
            source_span=SourceSpan(start=raw_event_start, end=raw_event_end),
            reason="semantic_conflict",
        )
        return (
            None,
            None,
            unresolved,
            [
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    raw_quote=candidate.evidence_quote,
                    issue_type="context_dependent_answer",
                    critical=False,
                    message="Câu trả lời ngắn phụ thuộc lượt trước nên không đủ làm clinical event độc lập.",
                )
            ],
        )

    raw_evidence = raw_transcript[raw_event_start:raw_event_end]
    concept_issues: list[EventExtractionIssue] = []
    concept_in_event = any(
        candidate.concept_quote.casefold() in quote.casefold()
        for quote in (candidate.evidence_quote, candidate.claim_quote)
    )
    if not concept_in_event:
        concept_issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                raw_quote=candidate.concept_quote,
                issue_type="concept_quote_not_grounded",
                critical=False,
                message=(
                    "concept_quote không nằm trong event source; dùng evidence_quote đã ground làm "
                    "fallback bảo thủ, không thêm specificity."
                ),
            )
        )
        candidate = candidate.model_copy(update={"concept_quote": candidate.evidence_quote})
    concept_match = _safe_quote_match(candidate.concept_quote, turn.text)
    claim_anchor: _QuoteMatch | str | None = None
    if concept_match == "ambiguous_quote":
        evidence_anchor = quote_match
        within_evidence = _safe_quote_match(
            candidate.concept_quote,
            turn.text[evidence_anchor.start : evidence_anchor.end],
        )
        if isinstance(within_evidence, _QuoteMatch):
            concept_match = _QuoteMatch(
                start=evidence_anchor.start + within_evidence.start,
                end=evidence_anchor.start + within_evidence.end,
                recovered=True,
            )
        else:
            claim_anchor = _safe_quote_match(candidate.claim_quote, turn.text)
        if isinstance(concept_match, str) and isinstance(claim_anchor, _QuoteMatch):
            within_claim = _safe_quote_match(
                candidate.concept_quote,
                turn.text[claim_anchor.start : claim_anchor.end],
            )
            if isinstance(within_claim, _QuoteMatch):
                concept_match = _QuoteMatch(
                    start=claim_anchor.start + within_claim.start,
                    end=claim_anchor.start + within_claim.end,
                    recovered=True,
                )
    if isinstance(concept_match, str):
        concept_issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                raw_quote=candidate.concept_quote,
                issue_type="concept_quote_not_grounded",
                critical=False,
                message=(
                    "concept_quote không ground duy nhất; dùng exact evidence span đã ground làm fallback bảo thủ."
                ),
            )
        )
        concept_match = quote_match
        candidate = candidate.model_copy(update={"concept_quote": candidate.evidence_quote})
    normalized_concept_start = turn.normalized_start + concept_match.start
    normalized_concept_end = turn.normalized_start + concept_match.end
    raw_concept_start, raw_concept_end = normalization.map_span_to_original(
        normalized_concept_start, normalized_concept_end
    )
    raw_concept = raw_transcript[raw_concept_start:raw_concept_end]
    documentation_context = _derive_documentation_context(
        turn.speaker,
        candidate.event_type,
        candidate.temporal_status,
    )
    verification_status = candidate.verification_status or "not_applicable"
    event_id = _event_id(
        source_id,
        turn_index,
        raw_event_start,
        raw_event_end,
        candidate,
        documentation_context,
        verification_status,
    )
    qualifiers, qualifier_issues = _ground_qualifiers(
        candidate,
        event_index,
        turn_index,
        event_id,
        turn.text,
        turn.normalized_start,
        raw_transcript,
        normalization,
        event_match=quote_match,
    )
    grounded_claim = _ground_claim(
        candidate,
        event_index=event_index,
        event_id=event_id,
        turn_index=turn_index,
        event_match=quote_match,
        raw_event_start=raw_event_start,
        raw_event_end=raw_event_end,
        raw_evidence=raw_evidence,
        qualifiers=qualifiers,
        documentation_context=documentation_context,
        source_id=source_id,
        raw_transcript=raw_transcript,
        normalization=normalization,
        short_answer=short_answer,
    )
    grounded_claim_requires_review = _grounded_claim_requires_review(candidate, grounded_claim)
    grounded_claim_issues = [
        issue
        if grounded_claim_requires_review or issue.severity == "warning"
        else issue.model_copy(update={"severity": "warning"})
        for issue in grounded_claim.issues
    ]
    issues = [*concept_issues, *qualifier_issues, *grounded_claim_issues]
    if short_antecedent_inferred:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.antecedent.antecedent_quote if candidate.antecedent else None,
                issue_type="antecedent_inferred",
                critical=False,
                message="Câu hỏi lâm sàng gần nhất và duy nhất được gắn làm antecedent cho câu trả lời ngắn.",
            )
        )
    if question_clause_filtered:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.claim_quote,
                issue_type="question_clause_filtered",
                critical=False,
                message="Đã loại clause nghi vấn và chỉ ground clause assertion trong cùng lượt nói.",
            )
        )
    if turn_index_recovered:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.evidence_quote,
                issue_type="turn_index_recovered",
                critical=False,
                message=(
                    "Đã sửa turn_index từ "
                    f"{declared_turn_index} sang {turn_index} bằng evidence và claim "
                    "khớp duy nhất ở speaker tương thích."
                ),
            )
        )
    if patient_condition_reclassified:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.evidence_quote,
                issue_type="patient_condition_reclassified",
                critical=False,
                message=(
                    "Condition từ lượt bệnh nhân được phân loại lại thành "
                    f"{candidate.event_type} để giữ claim trong Subjective."
                ),
            )
        )
    if normalized_modifiers:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.claim_quote,
                issue_type="modifier_normalized",
                critical=False,
                message=(
                    "Assertion/temporality được chuẩn hóa deterministically từ cue cùng scope: "
                    + ", ".join(normalized_modifiers)
                    + "."
                ),
            )
        )
    if quote_match.recovered:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.evidence_quote,
                issue_type="normalized_quote_recovered",
                critical=False,
                message="Evidence được khôi phục bằng đối sánh case/whitespace/punctuation hữu hạn.",
            )
        )

    contract_error = _semantic_contract_error(
        candidate,
        documentation_context,
        verification_status,
    )
    validation_status = "accepted"
    unresolved: UnresolvedClinicalSpan | None = None
    provenance_error = _provenance_error(candidate, turn.speaker)
    grounded_candidate = candidate.model_copy(update={"claim_quote": grounded_claim.text})
    consistency_error, consistency_issue_type = _consistency_error(grounded_candidate, documentation_context)
    if (
        short_answer
        and grounded_claim.resolution == "cross_turn_resolved"
        and candidate.temporal_status == "planned"
        and consistency_issue_type == "modifier_not_grounded"
    ):
        consistency_error = None
    review_error = provenance_error or contract_error or consistency_error
    review_issue_type = (
        "provenance_conflict"
        if provenance_error
        else "semantic_contract_error"
        if contract_error
        else consistency_issue_type
    )
    if review_error or grounded_claim_requires_review:
        validation_status = "needs_review"
        if review_error:
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=candidate.evidence_quote,
                    issue_type=review_issue_type,
                    message=review_error,
                )
            )
        unresolved = UnresolvedClinicalSpan(
            source_id=source_id,
            turn_index=turn_index,
            quote=raw_transcript[raw_event_start:raw_event_end],
            source_span=SourceSpan(start=raw_event_start, end=raw_event_end),
            reason="semantic_conflict",
        )
    elif _missing_safety_qualifier(candidate, qualifier_issues):
        validation_status = "needs_review"
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.evidence_quote,
                issue_type="safety_qualifier_missing",
                message="Qualifier an toàn của chỉ định thuốc không ground/validate được; cần bác sĩ xác minh.",
            )
        )
    elif (
        concept_issues
        or qualifier_issues
        or grounded_claim_issues
        or quote_match.recovered
        or turn_index_recovered
        or patient_condition_reclassified
        or normalized_modifiers
    ):
        validation_status = "accepted_with_warning"

    if _looks_non_atomic(candidate.event_type, candidate.evidence_quote):
        if validation_status == "accepted":
            validation_status = "accepted_with_warning"
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.evidence_quote,
                issue_type="non_atomic_event",
                critical=False,
                message="Evidence có dấu hiệu chứa nhiều clinical claim; cần tách event ở extraction.",
            )
        )

    if grounded_claim.resolution != "cross_turn_resolved" and _looks_non_clinical_fragment(
        candidate, grounded_claim.text
    ):
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=candidate.claim_quote,
                issue_type="non_clinical_fragment",
                critical=False,
                message="Location-only, small-talk hoặc generic concern không phải clinical claim.",
            )
        )
        return None, None, None, issues

    concept_source = grounded_claim.text if short_answer else raw_concept
    primary_context = grounded_claim.evidence[0]
    modifiers = extract_clinical_modifiers(
        event_id,
        primary_context.context_quote,
        raw_start=primary_context.context_span.start if primary_context.context_span else raw_event_start,
    )
    display_text = (
        grounded_claim.text
        if short_answer or grounded_claim.resolution == "cross_turn_resolved"
        else _atomic_display_text(
            raw_evidence,
            qualifiers,
            documentation_context,
            concept=raw_concept,
            claim_quote=candidate.claim_quote,
            polarity=candidate.polarity,
        )
    )
    event = ClinicalEvent(
        event_id=event_id,
        event_type=candidate.event_type,
        documentation_context=documentation_context,
        source_speaker=turn.speaker,
        concept=_derive_concept(
            concept_source,
            candidate.event_type,
            documentation_context,
            claim_quote=grounded_claim.text,
        ),
        display_text=display_text,
        polarity=candidate.polarity,
        temporal_status=candidate.temporal_status,
        verification_status=verification_status,
        qualifiers=qualifiers,
        modifiers=modifiers,
        evidence=list(grounded_claim.evidence),
        validation_status=validation_status,
        claim_resolution=grounded_claim.resolution,
    )
    return event, None, unresolved, issues


def _ground_claim(
    candidate: CandidateClinicalEvent,
    *,
    event_index: int,
    event_id: str,
    turn_index: int,
    event_match: _QuoteMatch,
    raw_event_start: int,
    raw_event_end: int,
    raw_evidence: str,
    qualifiers: Sequence[ClinicalQualifier],
    documentation_context: DocumentationContext,
    source_id: str,
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
    short_answer: bool = False,
) -> _GroundedClaim:
    turn = normalization.turns[turn_index]
    issues: list[EventExtractionIssue] = []
    requires_review = False
    resolution = "source_complete"
    trimmed_discourse_tail = False
    claim_match = _safe_quote_match(
        candidate.evidence_quote if short_answer else candidate.claim_quote,
        turn.text,
    )
    if isinstance(claim_match, str):
        recovered_claim = _containing_assertive_clause(turn.text, event_match)
        if recovered_claim is not None:
            claim_start, claim_end = normalization.map_span_to_original(
                turn.normalized_start + recovered_claim.start,
                turn.normalized_start + recovered_claim.end,
            )
            source_claim = raw_transcript[claim_start:claim_end]
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=candidate.claim_quote,
                    issue_type="claim_quote_not_grounded",
                    critical=False,
                    message=(
                        "claim_quote của model không ground; đã phục hồi clause nguồn duy nhất chứa evidence_quote."
                    ),
                )
            )
        else:
            requires_review = True
            claim_start, claim_end = raw_event_start, raw_event_end
            source_claim = raw_evidence
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=candidate.claim_quote,
                    issue_type="claim_quote_not_grounded",
                    message="claim_quote không ground được duy nhất trong target turn.",
                )
            )
    else:
        claim_start, claim_end = normalization.map_span_to_original(
            turn.normalized_start + claim_match.start,
            turn.normalized_start + claim_match.end,
        )
        source_claim = raw_transcript[claim_start:claim_end]
        if not (claim_match.start <= event_match.start and event_match.end <= claim_match.end):
            recovered_claim = _containing_assertive_clause(turn.text, event_match)
            if recovered_claim is not None:
                claim_start, claim_end = normalization.map_span_to_original(
                    turn.normalized_start + recovered_claim.start,
                    turn.normalized_start + recovered_claim.end,
                )
                source_claim = raw_transcript[claim_start:claim_end]
                issues.append(
                    _issue(
                        event_index=event_index,
                        turn_index=turn_index,
                        event_id=event_id,
                        raw_quote=candidate.claim_quote,
                        issue_type="claim_quote_incomplete",
                        critical=False,
                        message=(
                            "claim_quote không chứa evidence; đã phục hồi clause nguồn duy nhất chứa evidence_quote."
                        ),
                    )
                )
            else:
                requires_review = True
                issues.append(
                    _issue(
                        event_index=event_index,
                        turn_index=turn_index,
                        event_id=event_id,
                        raw_quote=candidate.claim_quote,
                        issue_type="claim_quote_incomplete",
                        message="claim_quote không chứa trọn evidence_quote của event.",
                    )
                )

        evidence_end_in_claim = raw_event_end - claim_start
        discourse_tail = source_claim[evidence_end_in_claim:]
        if re.match(
            r"^\s*,\s*(?:điều đó|việc đó|cái đó)\s+(?:không có nhiều ý nghĩa|"
            r"không quan trọng|chỉ là|là tin tốt)\b",
            discourse_tail,
            flags=re.IGNORECASE,
        ):
            source_claim = source_claim[:evidence_end_in_claim].rstrip(" ,:;")
            claim_end = raw_event_end
            trimmed_discourse_tail = True

    evidence: list[EventEvidence] = [
        EventEvidence(
            source_id=source_id,
            turn_index=turn_index,
            mention_quote=raw_evidence,
            context_quote=source_claim,
            mention_span=SourceSpan(start=raw_event_start, end=raw_event_end),
            context_span=SourceSpan(start=claim_start, end=claim_end),
        )
    ]

    resolved_claim = source_claim
    if short_answer and candidate.antecedent is not None:
        short_resolution = _resolve_short_answer_surface(
            candidate,
            answer_turn_index=turn_index,
            source_id=source_id,
            raw_transcript=raw_transcript,
            normalization=normalization,
        )
        if short_resolution is None:
            requires_review = True
        else:
            resolved_claim, antecedent_evidence = short_resolution
            evidence.append(antecedent_evidence)
            resolution = "cross_turn_resolved"
    antecedent = None if trimmed_discourse_tail or short_answer else candidate.antecedent
    if antecedent is None:
        antecedent = _infer_bounded_antecedent(
            resolved_claim,
            turn_index=turn_index,
            normalization=normalization,
        )
        if antecedent is not None:
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=antecedent.antecedent_quote,
                    issue_type="antecedent_inferred",
                    critical=False,
                    message="Antecedent duy nhất được suy ra deterministically trong cửa sổ bốn lượt.",
                )
            )
    if antecedent is not None:
        antecedent_issue: tuple[str, str] | None = None
        if _ANAPHOR_RE.fullmatch(antecedent.anaphor_quote.strip()) is None:
            antecedent_issue = (
                "antecedent_not_grounded",
                "anaphor_quote không phải đại từ được phép giải đồng tham chiếu.",
            )
        elif not max(0, turn_index - _MAX_CONTEXT_TURNS) <= antecedent.antecedent_turn_index <= turn_index:
            antecedent_issue = (
                "antecedent_out_of_window",
                "Antecedent nằm ngoài target turn và bốn lượt context trước.",
            )
        elif normalization.turns[antecedent.antecedent_turn_index].speaker != turn.speaker:
            antecedent_issue = (
                "antecedent_speaker_conflict",
                "Không ghép đại từ trong lời bệnh nhân với đối tượng chỉ xuất hiện trong lời bác sĩ.",
            )
        anaphor_matches = list(re.finditer(re.escape(antecedent.anaphor_quote), resolved_claim, flags=re.IGNORECASE))
        if antecedent_issue is None and len(anaphor_matches) != 1:
            antecedent_issue = (
                "antecedent_ambiguous" if len(anaphor_matches) > 1 else "antecedent_not_grounded",
                "anaphor_quote không match duy nhất trong claim_quote.",
            )

        antecedent_match: _QuoteMatch | str | None = None
        antecedent_turn = None
        if antecedent_issue is None:
            antecedent_turn = normalization.turns[antecedent.antecedent_turn_index]
            antecedent_match = _safe_quote_match(antecedent.antecedent_quote, antecedent_turn.text)
            if isinstance(antecedent_match, str):
                antecedent_issue = (
                    "antecedent_ambiguous" if antecedent_match == "ambiguous_quote" else "antecedent_not_grounded",
                    "antecedent_quote không match duy nhất trong lượt đã khai báo.",
                )
        if antecedent_issue is None and (
            _ANTECEDENT_MODIFIER_RE.search(antecedent.antecedent_quote)
            or len(_fold_words(antecedent.antecedent_quote)) > 16
            or re.search(rf"{NOT_DECIMAL_SEPARATOR}[,;?!]", antecedent.antecedent_quote)
            or re.match(
                r"^(?:tôi|mình|bệnh nhân|bác sĩ|ông|bà|anh|chị|em|cháu)\b",
                antecedent.antecedent_quote.strip(),
                flags=re.IGNORECASE,
            )
        ):
            antecedent_issue = (
                "antecedent_modifier_conflict",
                "Antecedent phải là cụm đối tượng và không được đưa thêm modifier lâm sàng.",
            )

        if antecedent_issue is not None:
            requires_review = True
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=antecedent.antecedent_quote,
                    issue_type=antecedent_issue[0],
                    message=antecedent_issue[1],
                )
            )
        else:
            assert antecedent_turn is not None and isinstance(antecedent_match, _QuoteMatch)
            anaphor_match = anaphor_matches[0]
            antecedent_start, antecedent_end = normalization.map_span_to_original(
                antecedent_turn.normalized_start + antecedent_match.start,
                antecedent_turn.normalized_start + antecedent_match.end,
            )
            raw_antecedent = raw_transcript[antecedent_start:antecedent_end]
            resolved_claim = (
                resolved_claim[: anaphor_match.start()] + raw_antecedent + resolved_claim[anaphor_match.end() :]
            )
            if raw_antecedent.casefold() not in resolved_claim[: anaphor_match.start()].casefold():
                resolved_claim = re.sub(
                    r"\b(đã\s+từng\s+bị)(\s+(?:một|hai|ba|\d+)\s+lần)\b",
                    lambda match: f"{match.group(1)} {raw_antecedent}{match.group(2)}",
                    resolved_claim,
                    count=1,
                    flags=re.IGNORECASE,
                )
            evidence.append(
                EventEvidence(
                    source_id=source_id,
                    turn_index=antecedent.antecedent_turn_index,
                    mention_quote=raw_antecedent,
                    context_quote=raw_antecedent,
                    mention_span=SourceSpan(start=antecedent_start, end=antecedent_end),
                    context_span=SourceSpan(start=antecedent_start, end=antecedent_end),
                )
            )
            resolution = (
                "same_turn_resolved" if antecedent.antecedent_turn_index == turn_index else "cross_turn_resolved"
            )

    if _ambiguous_anaphor_matches(resolved_claim):
        requires_review = True
        numeric_ambiguity = bool(
            re.search(
                r"\d|\b(?:một|hai|ba|bốn|tư|năm|sáu|bảy|tám|chín|mười)"
                r"\s+(?:mươi|trăm|nghìn|triệu)\b",
                resolved_claim,
                flags=re.IGNORECASE,
            )
        )
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=resolved_claim,
                issue_type="safety_qualifier_missing" if numeric_ambiguity else "incomplete_claim",
                message=(
                    "Numeric value còn đại từ mơ hồ nên không xác định được concept/unit owner an toàn."
                    if numeric_ambiguity
                    else "Claim còn đại từ mơ hồ chưa có antecedent được ground an toàn."
                ),
            )
        )

    completed_claim, subject_added = _complete_claim_subject(resolved_claim, documentation_context)
    completed_claim, normalized_surfaces = _normalize_claim_surface(completed_claim, qualifiers)
    for raw_value, normalized_value in normalized_surfaces:
        issues.append(
            _issue(
                event_index=event_index,
                turn_index=turn_index,
                event_id=event_id,
                raw_quote=raw_value,
                issue_type="surface_normalized",
                critical=False,
                message=f"Surface qualifier được chuẩn hóa có provenance: {raw_value} -> {normalized_value}.",
            )
        )
    if resolution == "source_complete" and subject_added:
        resolution = "subject_completed"
    return _GroundedClaim(
        text=completed_claim,
        evidence=tuple(_deduplicate_evidence(evidence)),
        resolution=resolution,
        requires_review=requires_review,
        issues=tuple(issues),
    )


_DISPLAY_TIME_UNITS = {
    "hour": "giờ",
    "day": "ngày",
    "week": "tuần",
    "month": "tháng",
    "year": "năm",
}


def _normalized_qualifier_surface(qualifier: ClinicalQualifier) -> str | None:
    normalized = qualifier.normalized
    if qualifier.normalization_status != "success" or normalized is None:
        return None
    value = str(normalized.value)
    if qualifier.type in {"duration", "followup_interval"}:
        unit = _DISPLAY_TIME_UNITS.get(normalized.unit or "")
        return f"{value} {unit}" if unit else None
    if qualifier.type in {"dose", "value"}:
        raw_number = re.search(r"\d+(?:[.,]\d+)?", qualifier.raw_value)
        canonical_units = {"mg", "mL", "mcg", "mmHg"}
        if raw_number:
            if normalized.unit not in canonical_units:
                return None
            return f"{raw_number.group(0)} {normalized.unit}"
        return f"{value} {normalized.unit}".strip() if normalized.unit else value
    if qualifier.type == "frequency" and normalized.unit:
        if normalized.unit == "times":
            return f"{value} lần"
        if normalized.unit.startswith("times_per_"):
            period = _DISPLAY_TIME_UNITS.get(normalized.unit.removeprefix("times_per_"))
            return f"{value} lần/{period}" if period else None
    if qualifier.type == "unit" and isinstance(normalized.value, str):
        return normalized.value
    return None


def _normalize_claim_surface(
    claim: str,
    qualifiers: Sequence[ClinicalQualifier],
) -> tuple[str, list[tuple[str, str]]]:
    """Normalize only one uniquely grounded qualifier occurrence; raw evidence is untouched."""

    result = claim
    changes: list[tuple[str, str]] = []
    for qualifier in qualifiers:
        surface = _normalized_qualifier_surface(qualifier)
        if not surface or surface.casefold() == qualifier.raw_value.casefold():
            continue
        matches = list(re.finditer(re.escape(qualifier.raw_value), result, flags=re.IGNORECASE))
        if len(matches) != 1:
            continue
        match = matches[0]
        result = result[: match.start()] + surface + result[match.end() :]
        changes.append((qualifier.raw_value, surface))
    return result, changes


def _complete_claim_subject(text: str, documentation_context: DocumentationContext) -> tuple[str, bool]:
    claim = " ".join(text.strip(" .,:;").split())
    claim = re.sub(
        r"^(?:(?:chắc chắn rồi|vâng|được rồi|ừm|ờ|okay|ok|có|không)\s*,\s*)+",
        "",
        claim,
        flags=re.IGNORECASE,
    )
    claim = re.sub(
        r"\b(?:ý tôi là|bạn biết đấy)\b\s*,?\s*",
        "",
        claim,
        flags=re.IGNORECASE,
    ).strip(" ,:;")
    if documentation_context == "patient_report":
        transformed = re.sub(
            r"^họ\s+đã\s+(?:bắt đầu\s+)?cho\s+tôi\b",
            "Bệnh nhân đã được cho",
            claim,
            count=1,
            flags=re.IGNORECASE,
        )
        transformed = re.sub(
            r"^họ\s+đã\s+kê(?:\s+đơn)?\s+cho\s+tôi\b",
            "Bệnh nhân đã được kê",
            transformed,
            count=1,
            flags=re.IGNORECASE,
        )
        transformed = re.sub(
            r"\bcủa\s+(?:tôi|mình)\b",
            "của bệnh nhân",
            transformed,
            flags=re.IGNORECASE,
        )
        transformed = re.sub(
            r"\b(lưng|chân|vai|đầu gối|mắt|hơi thở|huyết áp|đường huyết)\s+(?:tôi|mình)\b",
            r"\1 của bệnh nhân",
            transformed,
            flags=re.IGNORECASE,
        )
        transformed = re.sub(
            r"^mắt\s+của\s+bệnh nhân\s+(?:thì\s+)?chảy\s+nước\b",
            "Bệnh nhân bị chảy nước mắt",
            transformed,
            count=1,
            flags=re.IGNORECASE,
        )
        replaced, count = re.subn(
            r"^(?:tôi|mình)(?:\s*,\s*(?:tôi|mình))*\b",
            "Bệnh nhân",
            transformed,
            count=1,
            flags=re.IGNORECASE,
        )
        if count:
            claim = replaced
        else:
            claim = transformed
        claim = re.sub(r"(?<!chúng )\btôi\b", "bệnh nhân", claim, flags=re.IGNORECASE)
        claim = re.sub(
            r"^(đôi khi|thỉnh thoảng|hiện tại|gần đây)\s+bệnh nhân\b",
            lambda match: f"Bệnh nhân {match.group(1).casefold()}",
            claim,
            count=1,
            flags=re.IGNORECASE,
        )
        if re.match(r"^(?:bệnh nhân|người bệnh)\b", claim, flags=re.IGNORECASE):
            return claim, True
        if re.match(r"^chúng tôi\b", claim, flags=re.IGNORECASE):
            return f"Bệnh nhân cho biết {claim[0].lower()}{claim[1:]}", True
        body_subject = re.match(
            r"^(gần đây\s+)?(lưng|chân|vai|đầu gối|mắt|hơi thở|huyết áp|đường huyết|"
            r"vết loét|vết thương|cơn đau|triệu chứng)\s+của\s+bệnh nhân\b(.*)$",
            claim,
            flags=re.IGNORECASE,
        )
        if body_subject:
            temporal = body_subject.group(1) or ""
            return (
                f"Bệnh nhân cho biết {temporal}{body_subject.group(2)}{body_subject.group(3)}".strip(),
                True,
            )
        if re.match(
            r"^(?:gần đây\s+)?(?:vết loét|vết thương|cơn đau|triệu chứng)\b",
            claim,
            flags=re.IGNORECASE,
        ):
            return f"Bệnh nhân cho biết {claim}", True
        return f"Bệnh nhân {claim}", True

    claim = re.sub(
        r"\b(?:bạn|anh|chị|ông|bà)\b",
        "bệnh nhân",
        claim,
        flags=re.IGNORECASE,
    )
    if documentation_context == "clinician_observation":
        if re.match(r"^(?:khám|khám ghi nhận)\b", claim, flags=re.IGNORECASE):
            return claim, False
        replaced, count = re.subn(
            r"^(?:tôi|bác sĩ)(?:\s+(?:thấy|nhận thấy|ghi nhận|quan sát))?\b\s*",
            "Khám ghi nhận ",
            claim,
            count=1,
            flags=re.IGNORECASE,
        )
        if count:
            return replaced, True
        return f"Khám ghi nhận {claim}", True

    if documentation_context == "clinician_assessment":
        if re.match(r"^bác sĩ\s+đánh giá\b", claim, flags=re.IGNORECASE):
            return claim, False
        replaced, count = re.subn(
            r"^(?:(?:tôi|bác sĩ)(?:\s+(?:nghĩ|đánh giá|chẩn đoán)(?:\s+là)?)?|"
            r"(?:đánh giá|chẩn đoán)(?:\s+là)?)\b\s*",
            "Bác sĩ đánh giá ",
            claim,
            count=1,
            flags=re.IGNORECASE,
        )
        if count:
            return replaced, True
        return f"Bác sĩ đánh giá {claim}", True

    if re.match(r"^bác sĩ\s+dự kiến\b", claim, flags=re.IGNORECASE):
        return claim, False
    claim = re.sub(r"^chúng ta\s+sẽ\b", "sẽ", claim, count=1, flags=re.IGNORECASE)
    replaced, count = re.subn(
        r"^(?:tôi|bác sĩ)\b\s*",
        "Bác sĩ dự kiến ",
        claim,
        count=1,
        flags=re.IGNORECASE,
    )
    if count:
        return replaced, True
    return f"Bác sĩ dự kiến {claim}", True


def _deduplicate_evidence(evidence: Sequence[EventEvidence]) -> list[EventEvidence]:
    selected: list[EventEvidence] = []
    seen: set[tuple[int, int | None, int | None, str]] = set()
    for item in evidence:
        key = (
            item.turn_index,
            item.mention_span.start if item.mention_span else None,
            item.mention_span.end if item.mention_span else None,
            item.review_key or "",
        )
        if key not in seen:
            seen.add(key)
            selected.append(item)
    return selected


def _infer_bounded_antecedent(
    claim_quote: str,
    *,
    turn_index: int,
    normalization: TranscriptNormalizationResult,
) -> CandidateAntecedent | None:
    """Resolve one narrow clinical anaphor from exact source text, never semantics."""

    anaphors = _ambiguous_anaphor_matches(claim_quote)
    if len(anaphors) != 1 or not _COREFERENCE_PREDICATE_RE.search(claim_quote):
        return None
    anaphor = anaphors[0]
    target_speaker = normalization.turns[turn_index].speaker

    for context_index in range(turn_index, max(-1, turn_index - 3), -1):
        if normalization.turns[context_index].speaker != target_speaker:
            continue
        context_text = normalization.turns[context_index].text
        search_text = context_text
        if context_index == turn_index:
            claim_match = _safe_quote_match(claim_quote, context_text)
            if not isinstance(claim_match, _QuoteMatch):
                continue
            search_text = context_text[: claim_match.start + anaphor.start()]

        candidates: list[str] = []
        for pattern in _CLINICAL_OBJECT_PATTERNS:
            candidates.extend(match.group(0).strip() for match in pattern.finditer(search_text))
        candidates = [
            candidate for candidate in dict.fromkeys(candidates) if not _ANTECEDENT_MODIFIER_RE.search(candidate)
        ]
        richest = [
            candidate
            for candidate in candidates
            if not any(
                candidate.casefold() != other.casefold() and candidate.casefold() in other.casefold()
                for other in candidates
            )
        ]
        if len(richest) == 1:
            return CandidateAntecedent(
                anaphor_quote=anaphor.group(0),
                antecedent_turn_index=context_index,
                antecedent_quote=richest[0],
            )
        if len(richest) > 1:
            return None
    return None


def _ambiguous_anaphor_matches(text: str) -> list[re.Match[str]]:
    matches: list[re.Match[str]] = []
    for match in _ANAPHOR_RE.finditer(text):
        # These are locative/discourse deictics, not an essential clinical object.
        # A location-only event is rejected later by its event-type contract.
        if match.group(0).casefold() in {"ở đó", "chỗ đó"}:
            continue
        if match.group(0).casefold() in {"đó", "đây"} and _SAFE_DEICTIC_PREFIX_RE.search(text[: match.start()]):
            continue
        matches.append(match)
    return matches


def _recover_candidate_turn(
    candidate: CandidateClinicalEvent,
    declared_turn_index: int,
    normalization: TranscriptNormalizationResult,
) -> tuple[int, _QuoteMatch] | None:
    """Recover a packed record only from one source-complete compatible turn.

    Both the atomic evidence and its full claim must resolve uniquely in the
    same turn. This rejects paraphrases, repeated quotes, and matches from an
    incompatible speaker.
    """

    allowed_speakers = _allowed_recovery_speakers(candidate)
    matches: list[tuple[int, _QuoteMatch]] = []
    for turn_index, turn in enumerate(normalization.turns):
        if turn_index == declared_turn_index or turn.speaker not in allowed_speakers:
            continue
        evidence_match = _safe_quote_match(candidate.evidence_quote, turn.text)
        claim_match = _safe_quote_match(candidate.claim_quote, turn.text)
        if not isinstance(evidence_match, _QuoteMatch) or not isinstance(claim_match, _QuoteMatch):
            continue
        if not (claim_match.start <= evidence_match.start and evidence_match.end <= claim_match.end):
            continue
        matches.append((turn_index, evidence_match))
        if len(matches) > 1:
            return None
    return matches[0] if len(matches) == 1 else None


def _allowed_recovery_speakers(candidate: CandidateClinicalEvent) -> frozenset[str]:
    if candidate.event_type in {"symptom", "patient_belief"}:
        return frozenset({"patient"})
    if candidate.event_type == "condition":
        return frozenset({"doctor", "patient"})
    if candidate.event_type in {"observation", "investigation", "care_action"}:
        return frozenset({"doctor"})
    if candidate.event_type == "medication" and candidate.temporal_status == "planned":
        return frozenset({"doctor"})
    return frozenset({"doctor", "patient"})


def _normalize_patient_condition(
    candidate: CandidateClinicalEvent,
    turn_index: int,
    normalization: TranscriptNormalizationResult,
) -> tuple[CandidateClinicalEvent, bool]:
    """Route a patient-sourced condition to a Subjective event taxonomy.

    ``condition`` is reserved for clinician assessment.  Established disease
    reported by the patient is history; an unverified or self-asserted
    diagnosis is patient belief.  Both remain grounded patient reports and can
    be rendered in Subjective without becoming a trusted Assessment.
    """

    turn = normalization.turns[turn_index]
    if turn.speaker != "patient" or candidate.event_type != "condition":
        return candidate, False

    quote = " ".join(candidate.evidence_quote.casefold().split())
    is_established_history = not _is_patient_belief(quote) and (
        candidate.temporal_status in {"historical", "resolved"} or _has_history_evidence(quote)
    )
    event_type = "history" if is_established_history else "patient_belief"
    return (
        candidate.model_copy(
            update={
                "event_type": event_type,
                "verification_status": None,
            }
        ),
        True,
    )


def _is_patient_belief(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:tôi\s+)?(?:nghĩ|cho rằng|tưởng)|\b(?:có lẽ|chắc là|hình như)\b",
            text,
        )
    )


def _has_history_evidence(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:trước đây|tiền sử|bệnh nền|đã từng)\b|"
            r"\btừng\s+(?:được\s+)?(?:chẩn đoán|mắc|bị)\b|"
            r"\b(?:đã|mới|vừa|chưa)\s+(?:được\s+)?(?:chẩn đoán|phát hiện)\b|"
            r"\bđược\s+(?:chẩn đoán|xác nhận)\b|"
            r"\bbác sĩ\b.*\b(?:nói|bảo|chẩn đoán|xác nhận)\b|"
            r"\bđang\s+(?:được\s+)?(?:điều trị|theo dõi)\b",
            text,
        )
    )


def _ground_unresolved_quote(
    quote: str,
    turn_index: int,
    source_id: str,
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
) -> tuple[UnresolvedClinicalSpan | None, EventExtractionIssue]:
    turn = normalization.turns[turn_index]
    match = _safe_quote_match(quote, turn.text)
    if isinstance(match, str):
        return None, _issue(
            event_index=None,
            turn_index=turn_index,
            raw_quote=quote,
            issue_type=match,
            message="unresolved_quote không thể được ground trong đúng lượt nói.",
        )
    raw_start, raw_end = normalization.map_span_to_original(
        turn.normalized_start + match.start,
        turn.normalized_start + match.end,
    )
    unresolved = UnresolvedClinicalSpan(
        source_id=source_id,
        turn_index=turn_index,
        quote=raw_transcript[raw_start:raw_end],
        source_span=SourceSpan(start=raw_start, end=raw_end),
        reason="model_unresolved",
    )
    return unresolved, _issue(
        event_index=None,
        turn_index=turn_index,
        raw_quote=quote,
        issue_type="unresolved_clinical_quote",
        critical=False,
        message="Model nhận diện clinical span nhưng không chắc taxonomy; giữ lại để review.",
    )


def _ground_qualifiers(
    candidate: CandidateClinicalEvent,
    event_index: int,
    turn_index: int,
    event_id: str,
    turn_text: str,
    normalized_turn_start: int,
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
    *,
    event_match: _QuoteMatch,
) -> tuple[list[ClinicalQualifier], list[EventExtractionIssue]]:
    qualifiers: list[ClinicalQualifier] = []
    issues: list[EventExtractionIssue] = []
    for candidate_qualifier in candidate.qualifiers:
        if not qualifier_type_is_allowed(candidate.event_type, candidate_qualifier.kind):
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=candidate_qualifier.quote,
                    issue_type="invalid_qualifier_type",
                    critical=False,
                    message=(f"Qualifier '{candidate_qualifier.kind}' không hợp lệ cho '{candidate.event_type}'."),
                )
            )
            continue
        candidate_matches = _all_quote_matches(candidate_qualifier.quote, turn_text)
        if candidate_matches and not any(
            qualifier_surface_is_valid(candidate_qualifier.kind, turn_text, match.start, match.end)
            for match in candidate_matches
        ):
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=candidate_qualifier.quote,
                    issue_type="invalid_qualifier_surface",
                    critical=False,
                    message="Qualifier trùng từ vựng nhưng không mang nghĩa lâm sàng trong ngữ cảnh nguồn.",
                )
            )
            continue
        if candidate_qualifier.source_start is not None and candidate_qualifier.source_end is not None:
            start = candidate_qualifier.source_start
            end = candidate_qualifier.source_end
            if not (0 <= start < end <= len(turn_text) and turn_text[start:end] == candidate_qualifier.quote):
                issues.append(
                    _issue(
                        event_index=event_index,
                        turn_index=turn_index,
                        event_id=event_id,
                        raw_quote=candidate_qualifier.quote,
                        issue_type="qualifier_quote_not_found",
                        critical=False,
                        message="Qualifier source span nội bộ không còn khớp exact source turn.",
                    )
                )
                continue
            if not qualifier_surface_is_valid(candidate_qualifier.kind, turn_text, start, end):
                issues.append(
                    _issue(
                        event_index=event_index,
                        turn_index=turn_index,
                        event_id=event_id,
                        raw_quote=candidate_qualifier.quote,
                        issue_type="invalid_qualifier_surface",
                        critical=False,
                        message="Qualifier trùng từ vựng nhưng không mang nghĩa lâm sàng trong ngữ cảnh nguồn.",
                    )
                )
                continue
            raw_start, raw_end = normalization.map_span_to_original(
                normalized_turn_start + start,
                normalized_turn_start + end,
            )
            raw_value = raw_transcript[raw_start:raw_end]
            normalized, normalization_status = normalize_qualifier(candidate_qualifier.kind, raw_value)
            qualifiers.append(
                ClinicalQualifier(
                    qualifier_id=_qualifier_id(event_id, candidate_qualifier.kind, raw_start, raw_end),
                    type=candidate_qualifier.kind,
                    raw_value=raw_value,
                    normalized=normalized,
                    source_span=SourceSpan(start=raw_start, end=raw_end),
                    normalization_status=normalization_status,
                )
            )
            continue
        claim_match = _safe_quote_match(candidate.claim_quote, turn_text)
        scope_match = (
            claim_match
            if isinstance(claim_match, _QuoteMatch)
            else _containing_assertive_clause(turn_text, event_match)
        )
        if scope_match is not None and candidate.event_type in {
            "medication",
            "investigation",
            "care_action",
        }:
            local_scope = _coordinated_action_scope(turn_text, scope_match, event_match)
            if local_scope is not None:
                scope_match = local_scope
        matches = _all_quote_matches(candidate_qualifier.quote, turn_text)
        if scope_match is not None:
            matches = [match for match in matches if scope_match.start <= match.start and match.end <= scope_match.end]
        if not matches:
            issues.append(
                _issue(
                    event_index=event_index,
                    turn_index=turn_index,
                    event_id=event_id,
                    raw_quote=candidate_qualifier.quote,
                    issue_type="qualifier_quote_not_found",
                    critical=False,
                    message=("Qualifier không ground được trong exact source scope của event."),
                )
            )
            continue
        event_center = (event_match.start + event_match.end) / 2
        ranked = sorted(
            matches,
            key=lambda match: (
                0 if match.start < event_match.end and match.end > event_match.start else 1,
                abs(((match.start + match.end) / 2) - event_center),
                match.start,
            ),
        )
        match = ranked[0]
        if len(ranked) > 1:
            first_distance = abs(((ranked[0].start + ranked[0].end) / 2) - event_center)
            second_distance = abs(((ranked[1].start + ranked[1].end) / 2) - event_center)
            if first_distance == second_distance:
                issues.append(
                    _issue(
                        event_index=event_index,
                        turn_index=turn_index,
                        event_id=event_id,
                        raw_quote=candidate_qualifier.quote,
                        issue_type="qualifier_scope_ambiguous",
                        critical=False,
                        message="Qualifier có hai source occurrence cùng khoảng cách; không tự chọn scope.",
                    )
                )
                continue
        raw_start, raw_end = normalization.map_span_to_original(
            normalized_turn_start + match.start,
            normalized_turn_start + match.end,
        )
        raw_value = raw_transcript[raw_start:raw_end]
        normalized, normalization_status = normalize_qualifier(candidate_qualifier.kind, raw_value)
        qualifiers.append(
            ClinicalQualifier(
                qualifier_id=_qualifier_id(event_id, candidate_qualifier.kind, raw_start, raw_end),
                type=candidate_qualifier.kind,
                raw_value=raw_value,
                normalized=normalized,
                source_span=SourceSpan(start=raw_start, end=raw_end),
                normalization_status=normalization_status,
            )
        )
    return qualifiers, issues


def _all_quote_matches(quote: str, text: str) -> list[_QuoteMatch]:
    exact = list(re.finditer(re.escape(quote), text, re.IGNORECASE))
    if exact:
        return [_QuoteMatch(match.start(), match.end()) for match in exact]
    trimmed = quote.strip(" \t\r\n.,;:!?")
    if not trimmed:
        return []
    pattern = r"\s+".join(re.escape(token) for token in trimmed.split())
    return [
        _QuoteMatch(match.start(), match.end(), recovered=True) for match in re.finditer(pattern, text, re.IGNORECASE)
    ]


def _coordinated_action_scope(
    text: str,
    claim_match: _QuoteMatch,
    event_match: _QuoteMatch,
) -> _QuoteMatch | None:
    """Keep medication/action qualifiers inside the coordinated member owning the event."""

    if not (claim_match.start <= event_match.start and event_match.end <= claim_match.end):
        return None
    claim = text[claim_match.start : claim_match.end]
    cuts = [0]
    cuts.extend(match.end() for match in re.finditer(r"(?:;|,?\s+\b(?:và|kèm|nhưng|còn)\b)\s*", claim, re.I))
    cuts.append(len(claim))
    event_start = event_match.start - claim_match.start
    event_end = event_match.end - claim_match.start
    for start, end in zip(cuts, cuts[1:]):
        if start <= event_start and event_end <= end:
            while start < end and claim[start].isspace():
                start += 1
            return _QuoteMatch(claim_match.start + start, claim_match.start + end)
    return None


def _safe_quote_match(quote: str, text: str) -> _QuoteMatch | str:
    exact = list(re.finditer(re.escape(quote), text))
    if len(exact) == 1:
        return _QuoteMatch(exact[0].start(), exact[0].end())
    if len(exact) > 1:
        return "ambiguous_quote"

    trimmed = quote.strip(" \t\r\n.,;:!?")
    if trimmed:
        trimmed_matches = list(re.finditer(re.escape(trimmed), text))
        if len(trimmed_matches) == 1:
            match = trimmed_matches[0]
            return _QuoteMatch(match.start(), match.end(), recovered=True)
        if len(trimmed_matches) > 1:
            return "ambiguous_quote"

    tokens = trimmed.split()
    if not tokens:
        return "quote_not_found"
    flexible_pattern = r"\s+".join(re.escape(token) for token in tokens)
    flexible = list(re.finditer(flexible_pattern, text, flags=re.IGNORECASE))
    if len(flexible) == 1:
        match = flexible[0]
        return _QuoteMatch(match.start(), match.end(), recovered=True)
    if len(flexible) > 1:
        return "ambiguous_quote"
    return "quote_not_found"


def _recover_evidence_from_claim(
    candidate: CandidateClinicalEvent,
    turn_text: str,
) -> tuple[str, _QuoteMatch] | None:
    """Recover a bounded exact evidence span from unique grounded claim+concept anchors."""

    claim_match = _safe_quote_match(candidate.claim_quote, turn_text)
    if not isinstance(claim_match, _QuoteMatch):
        return None
    claim_text = turn_text[claim_match.start : claim_match.end]
    concept_match = _safe_quote_match(candidate.concept_quote, claim_text)
    if not isinstance(concept_match, _QuoteMatch):
        return None
    start = concept_match.start
    prefix = claim_text[max(0, start - 40) : start]
    cue_matches = list(
        re.finditer(
            r"\b(?:không|chưa|chẳng|phủ nhận|âm tính|có thể|có lẽ|nghi|không chắc|không rõ)\b\s*",
            prefix,
            flags=re.IGNORECASE,
        )
    )
    if cue_matches:
        start = max(0, concept_match.start - (len(prefix) - cue_matches[-1].start()))
    end = concept_match.end
    quote = claim_text[start:end].strip()
    if not quote:
        return None
    relative = claim_text.find(quote, start, end + 1)
    if relative < 0:
        return None
    return quote, _QuoteMatch(
        start=claim_match.start + relative,
        end=claim_match.start + relative + len(quote),
        recovered=True,
    )


def _containing_assertive_clause(text: str, evidence_match: _QuoteMatch) -> _QuoteMatch | None:
    """Recover the smallest grounded assertion containing a model-selected evidence span."""

    left_boundaries = [
        match.end() for match in re.finditer(rf"{NOT_DECIMAL_SEPARATOR}[.!?;,]\s*", text[: evidence_match.start])
    ]
    right_boundary = re.search(rf"{NOT_DECIMAL_SEPARATOR}[.!?;,]", text[evidence_match.end :])
    start = left_boundaries[-1] if left_boundaries else 0
    end = evidence_match.end + (right_boundary.start() if right_boundary else len(text) - evidence_match.end)
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if not (start <= evidence_match.start and evidence_match.end <= end):
        return None
    clause = text[start:end].strip()
    if not clause or _looks_like_question_claim(clause):
        return None
    return _QuoteMatch(start=start, end=end, recovered=True)


def _derive_documentation_context(
    speaker: str,
    event_type: str,
    temporal_status: str,
) -> DocumentationContext:
    # Symptoms are Subjective facts even when the clinician repeats the
    # patient's complaint. The event type captures the speech act more
    # accurately than noisy ACI speaker tags for this case.
    if event_type in {"symptom", "patient_belief"}:
        return "patient_report"
    if speaker == "patient":
        return "patient_report"
    if event_type == "condition":
        return "clinician_assessment"
    if event_type in {"investigation", "care_action"}:
        return "clinician_plan"
    if event_type == "medication" and temporal_status == "planned":
        return "clinician_plan"
    return "clinician_observation"


def derive_condition_verification_status(polarity: str, claim_quote: str) -> str:
    """Classify a doctor's condition assertion without treating all uncertainty as differential.

    A single tentative diagnosis (for example, ``tôi nghĩ ... có thể bị bong gân``)
    is a working diagnosis and may receive provisional ICD suggestions. Differential
    is reserved for explicit alternatives or rule-out language.
    """

    if polarity == "negated":
        return "refuted"
    if polarity == "affirmed":
        return "confirmed"
    if polarity == "unknown" or _UNDIFFERENTIATED_ASSESSMENT_RE.search(claim_quote):
        return "undifferentiated"
    if _EXPLICIT_DIFFERENTIAL_RE.search(claim_quote):
        return "differential"
    return "working"


def _semantic_contract_error(
    candidate: CandidateClinicalEvent,
    documentation_context: DocumentationContext,
    verification_status: str,
) -> str | None:
    if _looks_like_question_claim(candidate.claim_quote) or _looks_like_question_claim(candidate.evidence_quote):
        return "Câu hỏi khai thác hoặc xác nhận không phải clinical claim hay kế hoạch xử trí."
    if documentation_context == "clinician_plan" and _looks_like_exam_instruction(candidate.claim_quote):
        return "Hướng dẫn hoặc thao tác khám trong encounter không phải clinician Plan."
    is_assessment = documentation_context == "clinician_assessment"
    if is_assessment and verification_status == "not_applicable":
        return "Clinician condition yêu cầu verification_status."
    if not is_assessment and verification_status != "not_applicable":
        return "Event ngoài clinician assessment phải có verification_status=null."
    if documentation_context == "clinician_plan" and candidate.temporal_status != "planned":
        return "Clinician plan yêu cầu temporal_status='planned'."
    if verification_status == "differential" and candidate.polarity != "uncertain":
        return "Differential yêu cầu polarity='uncertain'."
    if verification_status == "working" and candidate.polarity not in {"affirmed", "uncertain"}:
        return "Working diagnosis yêu cầu polarity affirmed hoặc uncertain."
    if verification_status == "confirmed" and candidate.polarity != "affirmed":
        return "Confirmed assessment yêu cầu polarity='affirmed'."
    if verification_status == "refuted" and candidate.polarity != "negated":
        return "Refuted assessment yêu cầu polarity='negated'."
    return None


def _looks_like_question_claim(text: str) -> bool:
    quote = " ".join(text.casefold().split()).strip()
    if not quote:
        return False

    # Evidence for an atomic clinical claim must be assertive. If it still
    # contains a question mark, the extractor selected an interrogative
    # clause rather than an observation, assessment, or plan.
    if "?" in quote:
        return True

    starts_like_question = bool(
        re.match(
            r"^(?:bạn|ông|bà|anh|chị|em|cháu|bác|hãy|vui lòng|có|đã|bao giờ|bao lâu|khi nào|"
            r"tại sao|vì sao|liệu|ai|gì|ở đâu|bao nhiêu)\b",
            quote,
        )
    )
    ends_like_question = bool(re.search(r"\b(?:chưa|không|đúng không|phải không)$", quote))
    embedded_question = bool(
        re.search(r"\b(?:có|đã)\b.{0,100}\b(?:không|chưa)\b$", quote)
        or re.search(
            r"\b(?:bao lâu|bao nhiêu|(?<!bất cứ )khi nào|ở đâu|"
            r"cảm thấy không|nghe thấy không)\b",
            quote,
        )
    )
    instruction = bool(re.match(r"^(?:hãy|vui lòng)\b", quote))
    return (starts_like_question and ends_like_question) or embedded_question or instruction


def _looks_like_exam_instruction(text: str) -> bool:
    folded = _fold_for_key(text)
    normalized = " ".join(text.casefold().split())
    return bool(
        re.search(
            r"\b(?:kiem tra the chat|cuoc kiem tra nhanh|cui (?:nguoi|ve phia truoc)|"
            r"thang lung|nhin theo|an vao|cham vao|phan xa)\b",
            folded,
        )
        or re.search(
            r"^(?:(?:hãy|vui lòng|tôi (?:sẽ|muốn) (?:yêu cầu )?(?:bạn )?)\s+)?"
            r"(?:gập|duỗi|nâng|đẩy|kéo|cúi)\b",
            normalized,
        )
    )


def _assertive_clause_from_mixed_quote(text: str) -> str | None:
    """Return the sole assertive clause, empty for a pure question, or None when unchanged."""

    quote = " ".join(text.split()).strip()
    if not quote:
        return None
    raw_parts = [
        part.strip()
        for part in re.split(
            r"(?<=[?!.])\s+|[;\n]+|,\s+(?=(?:khám|ghi nhận|mri|ct|x-quang|huyết áp)\b)",
            quote,
            flags=re.IGNORECASE,
        )
        if part.strip(" ,;:.!?")
    ]
    parts = [(part.strip(" ,;:.!?"), part.rstrip().endswith("?")) for part in raw_parts]
    if len(parts) == 1:
        clean, has_question_mark = parts[0]
        return "" if has_question_mark or _looks_like_question_claim(clean) else None
    question_parts = [part for part, marked in parts if marked or _looks_like_question_claim(part)]
    assertive_parts = [part for part, marked in parts if not marked and not _looks_like_question_claim(part)]
    if question_parts and len(assertive_parts) == 1:
        return assertive_parts[0]
    return "" if question_parts and not assertive_parts else None


_CONTEXT_DEPENDENT_ANSWERS = frozenset(
    {
        "có",
        "không",
        "chưa",
        "vâng",
        "dạ",
        "đúng",
        "ừ",
        "ừm",
        "ờ",
        "uh",
        "uh huh",
        "mm hmm",
        "yes",
        "no",
        "not yet",
    }
)


def _looks_context_dependent_answer(text: str) -> bool:
    normalized = re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", text).casefold())
    compact = " ".join(normalized.split())
    if compact in _CONTEXT_DEPENDENT_ANSWERS:
        return True
    if compact in {"đau", "hơi đau", "rất đau", "khá đau", "một chút", "hơi một chút"}:
        return True
    return bool(
        len(compact.split()) <= 5
        and (
            re.fullmatch(r"\d+(?:[.,]\d+)?(?:\s+(?:giờ|ngày|tuần|tháng|năm|mg|ml|mcg))?", compact)
            or re.fullmatch(
                r"(?:một|hai|ba|bốn|tư|năm|sáu|bảy|tám|chín|mười)(?:\s+(?:giờ|ngày|tuần|tháng|năm|miligam|mililit|microgam))?",
                compact,
            )
            or compact in {"bên trái", "bên phải", "hai bên", "trái", "phải"}
        )
    )


def _short_answer_can_resolve(
    candidate: CandidateClinicalEvent,
    turn_index: int,
    normalization: TranscriptNormalizationResult,
) -> bool:
    antecedent = candidate.antecedent
    if antecedent is None:
        return False
    if not max(0, turn_index - _MAX_CONTEXT_TURNS) <= antecedent.antecedent_turn_index < turn_index:
        return False
    antecedent_turn = normalization.turns[antecedent.antecedent_turn_index]
    if isinstance(_safe_quote_match(antecedent.antecedent_quote, antecedent_turn.text), str):
        return False
    if not _looks_like_question_claim(antecedent.antecedent_quote):
        return False
    answer_turn = normalization.turns[turn_index]
    expected_question_speaker = "doctor" if answer_turn.speaker == "patient" else "patient"
    if antecedent_turn.speaker != expected_question_speaker:
        return False
    eligible_questions: list[tuple[int, str]] = []
    for context_index in range(max(0, turn_index - _MAX_CONTEXT_TURNS), turn_index):
        context_turn = normalization.turns[context_index]
        if context_turn.speaker != expected_question_speaker:
            continue
        marked_questions = [match.group(0).strip() for match in re.finditer(r"[^?!.]+\?", context_turn.text)]
        if marked_questions:
            eligible_questions.extend((context_index, question) for question in marked_questions)
        elif _looks_like_question_claim(context_turn.text):
            eligible_questions.append((context_index, context_turn.text))
    if not eligible_questions:
        return False
    latest_question_turn = max(index for index, _ in eligible_questions)
    questions_in_antecedent_turn = [
        question for index, question in eligible_questions if index == antecedent.antecedent_turn_index
    ]
    if latest_question_turn != antecedent.antecedent_turn_index or len(questions_in_antecedent_turn) != 1:
        return False
    compact = " ".join(re.sub(r"[^\w\s]", " ", candidate.evidence_quote.casefold()).split())
    if answer_turn.speaker == "patient":
        return candidate.event_type in {
            "symptom",
            "history",
            "allergy",
            "medication",
            "observation",
            "care_action",
        }
    if answer_turn.speaker == "doctor":
        if compact in _CONTEXT_DEPENDENT_ANSWERS:
            return False
        return (
            candidate.event_type in {"care_action", "investigation", "medication"}
            and candidate.temporal_status == "planned"
        )
    return False


def _infer_short_answer_antecedent(
    candidate: CandidateClinicalEvent,
    *,
    turn_index: int,
    normalization: TranscriptNormalizationResult,
) -> CandidateAntecedent | None:
    answer_speaker = normalization.turns[turn_index].speaker
    expected_speaker = "doctor" if answer_speaker == "patient" else "patient"
    answer = _fold_for_key(candidate.evidence_quote)
    for context_index in range(turn_index - 1, max(-1, turn_index - _MAX_CONTEXT_TURNS - 1), -1):
        turn = normalization.turns[context_index]
        if turn.speaker != expected_speaker:
            continue
        clauses = [
            match.group(0).strip()
            for match in re.finditer(r"[^?!.]+(?:\?|$)", turn.text)
            if _looks_like_question_claim(match.group(0).strip())
        ]
        clinical_questions = []
        for question in clauses:
            if _ambiguous_anaphor_matches(question):
                continue
            content = _fold_for_key(question)
            if answer in {"co", "vang", "da", "dung", "u", "um", "uh", "uh huh", "mm hmm", "yes"} and re.search(
                r"\b(?:gi|nao)\b",
                content,
            ):
                continue
            if re.search(
                r"\b(?:nghe thay|nhin theo|xac nhan ten|ngay sinh|khi toi|"
                r"an|cham|gap|duoi|cui|dung|nang|day|keo|van dong|"
                r"co tay|dau goi|phan xa|suc manh)\b",
                content,
            ):
                continue
            if (
                _CLINICAL_STATE_RE.search(content)
                or _MEDICATION_RE.search(content)
                or _ACTION_OBJECT_RE.search(content)
                or re.search(r"\b(?:di ung|hut thuoc|ruou|tien su|bao lau|bao nhieu)\b", content)
            ):
                clinical_questions.append(question)
        if len(clinical_questions) == 1:
            return CandidateAntecedent(
                anaphor_quote=candidate.evidence_quote,
                antecedent_turn_index=context_index,
                antecedent_quote=clinical_questions[0],
            )
        if len(clinical_questions) > 1:
            return None
    return None


def _question_proposition(
    question: str,
    *,
    antecedent_turn_index: int,
    normalization: TranscriptNormalizationResult,
) -> str | None:
    proposition = " ".join(question.strip(" \t\r\n.,;:!?").split())
    embedded_question = re.search(
        r"(?:^|[.!]\s+|,\s+)(?P<question>"
        r"(?:bạn|ông|bà|anh|chị|em|cháu|bác)\s+(?:có|đã)\s+.+)$",
        proposition,
        flags=re.IGNORECASE,
    )
    if embedded_question and embedded_question.start("question") > 0:
        proposition = embedded_question.group("question")
    proposition = re.sub(
        r"^(?:(?:được rồi|ừm|hmmm|mm-hmm|vậy|bây giờ|xin lỗi)\s*[,;:]?\s*)+",
        "",
        proposition,
        flags=re.IGNORECASE,
    )
    proposition = re.sub(
        r"^(?:(?:bạn|ông|bà|anh|chị|em|cháu|bác)\s+)?(?:có|đã)\s+",
        "",
        proposition,
        count=1,
        flags=re.IGNORECASE,
    )
    proposition = re.sub(
        r"\s+(?:chưa|không|đúng không|phải không)$",
        "",
        proposition,
        count=1,
        flags=re.IGNORECASE,
    )
    proposition = re.sub(r"\b(?:bao lâu|bao nhiêu|khi nào)\b", "", proposition, flags=re.IGNORECASE)
    proposition = re.sub(r"^rồi\b\s*", "", proposition, flags=re.IGNORECASE)
    proposition = re.sub(
        r"^(?:hãy|vui lòng|tôi muốn (?:bạn|ông|bà|anh|chị|em|cháu))\s+",
        "",
        proposition,
        count=1,
        flags=re.IGNORECASE,
    )
    proposition = " ".join(proposition.strip(" ,:;").split())
    generic = {"", "rồi", "thế nào", "như thế nào", "cảm thấy", "nghe thấy", "được"}
    if proposition.casefold() not in generic:
        return proposition

    candidates: list[str] = []
    for context_index in range(antecedent_turn_index - 1, max(-1, antecedent_turn_index - 3), -1):
        text = normalization.turns[context_index].text
        for pattern in _CLINICAL_OBJECT_PATTERNS:
            candidates.extend(match.group(0).strip() for match in pattern.finditer(text))
        if candidates:
            break
    richest = [
        item
        for item in dict.fromkeys(candidates)
        if not any(item.casefold() != other.casefold() and item.casefold() in other.casefold() for other in candidates)
    ]
    return richest[0] if len(richest) == 1 else None


def _resolve_short_answer_surface(
    candidate: CandidateClinicalEvent,
    *,
    answer_turn_index: int,
    source_id: str,
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
) -> tuple[str, EventEvidence] | None:
    antecedent = candidate.antecedent
    if antecedent is None or not _short_answer_can_resolve(candidate, answer_turn_index, normalization):
        return None
    antecedent_turn = normalization.turns[antecedent.antecedent_turn_index]
    match = _safe_quote_match(antecedent.antecedent_quote, antecedent_turn.text)
    if not isinstance(match, _QuoteMatch):
        return None
    raw_start, raw_end = normalization.map_span_to_original(
        antecedent_turn.normalized_start + match.start,
        antecedent_turn.normalized_start + match.end,
    )
    raw_question = raw_transcript[raw_start:raw_end]
    proposition = _question_proposition(
        raw_question,
        antecedent_turn_index=antecedent.antecedent_turn_index,
        normalization=normalization,
    )
    if not proposition:
        return None
    answer = candidate.evidence_quote.strip(" \t\r\n.,;:!?")
    folded_answer = answer.casefold()
    if folded_answer in {"không", "chưa", "no", "not yet"}:
        surface = f"không {proposition}" if folded_answer in {"không", "no"} else f"chưa {proposition}"
    elif folded_answer in {"có", "vâng", "dạ", "đúng", "yes"}:
        surface = proposition
    else:
        surface = f"{proposition} {answer}"
    return surface, EventEvidence(
        source_id=source_id,
        turn_index=antecedent.antecedent_turn_index,
        mention_quote=raw_question,
        context_quote=raw_question,
        mention_span=SourceSpan(start=raw_start, end=raw_end),
        context_span=SourceSpan(start=raw_start, end=raw_end),
    )


def _provenance_error(candidate: CandidateClinicalEvent, speaker: str) -> str | None:
    if speaker == "patient":
        if candidate.event_type == "condition":
            return "Condition do bệnh nhân nêu phải được phân loại patient_belief/history, không phải assessment."
        if candidate.event_type in {"investigation", "care_action"} and candidate.temporal_status == "planned":
            return "Kế hoạch investigation/care action không được lấy từ lượt nói của bệnh nhân."
        if candidate.event_type == "medication" and candidate.temporal_status == "planned":
            return "Chỉ định thuốc planned không được lấy từ lượt nói của bệnh nhân."
    if speaker == "doctor" and candidate.event_type == "patient_belief":
        return "Patient belief không được suy ra từ lượt nói của bác sĩ."
    return None


def _normalize_explicit_source_modifiers(
    candidate: CandidateClinicalEvent,
    speaker: str,
) -> tuple[CandidateClinicalEvent, tuple[str, ...]]:
    """Correct only modifiers that are explicit in the event's own source scope.

    This is intentionally narrower than interpreting the whole turn.  It fixes a
    structured-label error such as ``affirmed`` on ``không có phù mạch`` without
    letting a negation in a neighbouring clause change another event.
    """

    scope = _modifier_scope(candidate)
    update: dict[str, object] = {}
    normalized: list[str] = []

    if candidate.event_type != "condition" and candidate.verification_status is not None:
        update["verification_status"] = None
        normalized.append(f"verification_status:{candidate.verification_status}->null")

    attribute_only_negation = _negation_is_attribute_only(candidate, scope)
    if candidate.event_type != "condition" and _has_scoped_uncertainty(candidate, scope):
        if candidate.polarity != "uncertain":
            update["polarity"] = "uncertain"
            normalized.append(f"polarity:{candidate.polarity}->uncertain")
    elif candidate.event_type != "condition" and _has_scoped_negation(candidate, scope) and not attribute_only_negation:
        if candidate.polarity != "negated":
            update["polarity"] = "negated"
            normalized.append(f"polarity:{candidate.polarity}->negated")
    elif candidate.event_type != "condition" and candidate.polarity in {"negated", "uncertain", "unknown"}:
        # gpt-4o-mini occasionally carries a modifier from a neighbouring
        # clause into a plan/action. Without a cue in this event scope the
        # conservative assertion is that the stated action/finding exists.
        update["polarity"] = "affirmed"
        normalized.append(f"polarity:{candidate.polarity}->affirmed")

    if candidate.temporal_status == "active" and _has_scoped_resolved_cue(candidate, scope):
        update["temporal_status"] = "resolved"
        normalized.append("temporality:active->resolved")
    elif (
        speaker == "doctor"
        and candidate.temporal_status == "planned"
        and _has_scoped_uncertainty(candidate, scope)
        and re.search(r"\b(?:đã|trước đây|trước đó|previously|prior)\b", scope)
    ):
        update["temporal_status"] = "historical"
        normalized.append("temporality:planned->historical")
    elif (
        speaker == "doctor"
        and candidate.temporal_status in {"active", "unknown"}
        and candidate.event_type in {"medication", "investigation", "care_action"}
        and _has_scoped_plan_cue(candidate, scope)
    ):
        update["temporal_status"] = "planned"
        normalized.append(f"temporality:{candidate.temporal_status}->planned")

    return (candidate.model_copy(update=update), tuple(normalized)) if update else (candidate, ())


def _modifier_scope(candidate: CandidateClinicalEvent) -> str:
    claim = " ".join(candidate.claim_quote.casefold().split())
    evidence = " ".join(candidate.evidence_quote.casefold().split())
    matches = list(re.finditer(re.escape(evidence), claim))
    if len(matches) != 1:
        return evidence
    match = matches[0]
    before = claim[max(0, match.start() - 56) : match.start()]
    after = claim[match.end() : min(len(claim), match.end() + 48)]
    boundary = rf"{NOT_DECIMAL_SEPARATOR}(?:[.;!?]|\b(?:nhưng|trong khi|còn)\b)"
    before = re.split(boundary, before)[-1]
    after = re.split(boundary, after)[0]
    return f"{before}{evidence}{after}".strip(" ,:;")


def _has_scoped_uncertainty(candidate: CandidateClinicalEvent, scope: str) -> bool:
    evidence = candidate.evidence_quote.casefold()
    cue = re.compile(
        r"\b(?:có thể|có lẽ|dường như|hình như|nghi|nghĩ|chưa rõ|không chắc|"
        r"không rõ|chưa xác định|(?:không|chưa|cần|phải) loại trừ|chẩn đoán phân biệt|khả năng|"
        r"possible|likely|suspect|consider|rule out|cannot exclude|undifferentiated)\b"
    )
    return bool(cue.search(evidence) or cue.search(scope))


def _has_scoped_negation(candidate: CandidateClinicalEvent, scope: str) -> bool:
    if _has_scoped_uncertainty(candidate, scope):
        return False
    evidence = candidate.evidence_quote.casefold()
    cue = re.compile(r"\b(?:không|chưa|chẳng|phủ nhận|âm tính|no|not|denies|negative)\b")
    return bool(cue.search(evidence) or cue.search(scope))


def _negation_is_attribute_only(candidate: CandidateClinicalEvent, scope: str) -> bool:
    """Distinguish negated quality/control from denial of the clinical object."""

    text = f"{candidate.evidence_quote.casefold()} {scope}"
    return bool(
        re.search(
            r"\bkhông\s+(?:ổn\s+định|tốt|được\s+kiểm\s+soát|kiểm\s+soát\s+tốt|"
            r"cải\s+thiện|bình\s+thường|quá\s+tệ)\b",
            text,
        )
    )


def _has_scoped_resolved_cue(candidate: CandidateClinicalEvent, scope: str) -> bool:
    text = f"{candidate.evidence_quote.casefold()} {scope}"
    return bool(re.search(r"\b(?:đã khỏi|đã hết|thì khỏi|thì hết|không còn|resolved|gone|no longer)\b", text))


def _has_scoped_plan_cue(candidate: CandidateClinicalEvent, scope: str) -> bool:
    text = f"{scope} {candidate.evidence_quote.casefold()}".strip()
    return bool(
        re.search(
            r"\b(?:sẽ|dự kiến|kế hoạch|tái khám|muốn|cần|nên|chỉ định|kê đơn|đề nghị|yêu cầu|"
            r"tiến hành|theo dõi|giới thiệu|gặp lại|sắp xếp|khuyến nghị|bắt đầu|tiếp tục|"
            r"tăng|ngừng|uống|dùng|thực hiện|chụp|kê|cho|thử|xem xét|take|follow up|"
            r"plan|order|prescribe|start|continue|stop|increase)\b",
            text,
        )
    )


def _consistency_error(
    candidate: CandidateClinicalEvent,
    documentation_context: DocumentationContext,
) -> tuple[str | None, str]:
    quote = " ".join(candidate.claim_quote.casefold().split())
    modifier_scope = _modifier_scope(candidate)
    explicit_negation = _has_scoped_negation(candidate, modifier_scope) and not _negation_is_attribute_only(
        candidate, modifier_scope
    )
    uncertainty_scope = _has_scoped_uncertainty(candidate, modifier_scope)
    if candidate.polarity == "affirmed" and explicit_negation and not uncertainty_scope:
        return "Evidence có phủ định rõ nhưng candidate được gắn polarity='affirmed'.", "assertion_conflict"
    if candidate.polarity == "affirmed" and uncertainty_scope:
        return "Evidence có uncertainty rõ nhưng candidate được gắn polarity='affirmed'.", "assertion_conflict"

    resolved_cues = _has_scoped_resolved_cue(candidate, modifier_scope)
    planned_cues = _has_scoped_plan_cue(candidate, modifier_scope)
    if candidate.temporal_status == "active" and resolved_cues:
        return (
            "Evidence mô tả tình trạng đã hết nhưng candidate được gắn temporal_status='active'.",
            "temporality_conflict",
        )
    if (
        candidate.temporal_status == "active"
        and planned_cues
        and documentation_context == "clinician_observation"
        and candidate.event_type in {"medication", "investigation", "care_action"}
    ):
        return (
            "Evidence mô tả kế hoạch tương lai nhưng candidate được gắn temporal_status='active'.",
            "temporality_conflict",
        )

    negation_supported = explicit_negation
    uncertainty_supported = uncertainty_scope or bool(re.search(r"\b(?:khoảng|hơi)\b", modifier_scope))
    historical_supported = bool(
        re.search(
            r"\b(?:trước đây|tiền sử|đã|đã từng|hồi|cách đây|tôi nhớ|nhớ|năm\s+\d{4}|"
            r"tháng\s+\d{1,2}|(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|\d+)\s+"
            r"(?:ngày|tuần|tháng|năm)\s+trước|bắt đầu|history|previously|prior|used to)\b",
            quote,
        )
    )
    planned_supported = _has_scoped_plan_cue(candidate, modifier_scope)
    if candidate.polarity == "negated" and (not negation_supported or uncertainty_scope):
        return "Polarity phủ định không có cue phủ định cùng scope trong claim source.", "modifier_not_grounded"
    if candidate.polarity == "uncertain" and not uncertainty_supported:
        return "Polarity không chắc chắn không có cue uncertainty trong claim source.", "modifier_not_grounded"
    if candidate.temporal_status == "historical" and not historical_supported:
        return "Temporality quá khứ không có cue thời gian trong claim source.", "modifier_not_grounded"
    if candidate.temporal_status == "resolved" and not resolved_cues:
        return "Temporality resolved không có cue đã khỏi/hết trong claim source.", "modifier_not_grounded"
    if candidate.temporal_status == "planned" and not planned_supported:
        return "Temporality planned không có cue kế hoạch trong claim source.", "modifier_not_grounded"
    return None, "semantic_contract_error"


def _grounded_claim_requires_review(
    candidate: CandidateClinicalEvent,
    grounded_claim: _GroundedClaim,
) -> bool:
    """Keep blocking only when unresolved context can change clinical safety.

    A fully grounded atomic evidence span is still useful when a non-numeric
    discourse anaphor in the wider claim cannot be completed. Numeric ownership
    and explicit antecedent modifier conflicts remain fail-closed.
    """

    if not grounded_claim.requires_review:
        return False
    blocking_types = {"safety_qualifier_missing", "antecedent_modifier_conflict"}
    if any(issue.issue_type in blocking_types for issue in grounded_claim.issues):
        return True
    context_dependent_core = _looks_context_dependent_answer(candidate.evidence_quote) or bool(
        _ANAPHOR_RE.search(candidate.concept_quote)
    )
    if context_dependent_core and any(
        issue.issue_type.startswith("antecedent_") or issue.issue_type == "incomplete_claim"
        for issue in grounded_claim.issues
    ):
        return True
    return False


def _missing_safety_qualifier(
    candidate: CandidateClinicalEvent,
    qualifier_issues: list[EventExtractionIssue],
) -> bool:
    if candidate.event_type != "medication" or candidate.temporal_status != "planned":
        return False
    safety_quotes = {
        qualifier.quote for qualifier in candidate.qualifiers if qualifier.kind in {"dose", "route", "frequency"}
    }
    return any(issue.raw_quote in safety_quotes for issue in qualifier_issues)


def _review_candidate(
    candidate: CandidateClinicalEvent,
    turn_index: int,
    alignment: str,
) -> ReviewCandidate:
    verification_status = candidate.verification_status or "not_applicable"
    reason = "evidence_ambiguous" if alignment == "ambiguous" else "evidence_not_located"
    key = "|".join(
        (
            str(turn_index),
            candidate.evidence_quote,
            candidate.event_type,
            candidate.polarity,
            candidate.temporal_status,
            verification_status,
        )
    )
    return ReviewCandidate(
        review_id="rev_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16],
        turn_index=turn_index,
        evidence_quote=candidate.evidence_quote,
        event_type=candidate.event_type,
        polarity=candidate.polarity,
        temporal_status=candidate.temporal_status,
        verification_status=verification_status,
        qualifiers=candidate.qualifiers,
        evidence_alignment=alignment,
        criticality=_criticality(candidate),
        reason=reason,
    )


def _criticality(candidate: CandidateClinicalEvent) -> str:
    if candidate.event_type in {"condition", "allergy"}:
        return "review_sensitive"
    if candidate.event_type == "medication" and candidate.temporal_status == "planned":
        return "review_sensitive"
    return "routine"


def _looks_non_atomic(event_type: str, quote: str) -> bool:
    fragments = [
        fragment.strip(" ,;:")
        for fragment in re.split(
            r"\s*;\s*|,\s*(?:nhưng|và|còn|kèm)\s+|\s+(?:nhưng|kèm|và)\s+",
            quote,
            flags=re.IGNORECASE,
        )
        if fragment.strip(" ,;:")
    ]
    if len(fragments) < 2:
        return False
    head_pattern = re.compile(
        r"\b(?:đau|sưng|ho|sốt|nôn|khó thở|hụt hơi|vết thương|vết loét|hoại tử|"
        r"huyết áp|mạch|nhiệt độ|đường huyết|xét nghiệm|chụp|kê|uống|tiêm|bôi|"
        r"tái khám|gặp lại|theo dõi)\b",
        re.IGNORECASE,
    )
    heads = [match.group(0).casefold() if (match := head_pattern.search(fragment)) else None for fragment in fragments]
    independent = [head for head in heads if head]
    if len(independent) < 2:
        return False
    if len(set(independent)) > 1:
        return True
    negation_scopes = {bool(re.search(r"\b(?:không|chưa|chẳng)\b", fragment, re.I)) for fragment in fragments}
    return len(negation_scopes) > 1 and event_type in {"symptom", "observation", "condition"}


def _derive_concept(
    raw_evidence: str,
    event_type: str,
    context: DocumentationContext,
    *,
    claim_quote: str = "",
) -> str:
    concept = enrich_concept_from_claim(raw_evidence, claim_quote, event_type)
    return concept or raw_evidence.strip()


def _source_id(raw_transcript: str) -> str:
    return "src_" + hashlib.sha256(raw_transcript.encode("utf-8")).hexdigest()[:16]


def _event_id(
    source_id: str,
    turn_index: int,
    raw_start: int,
    raw_end: int,
    candidate: CandidateClinicalEvent,
    documentation_context: str,
    verification_status: str,
) -> str:
    key = "|".join(
        (
            source_id,
            str(turn_index),
            str(raw_start),
            str(raw_end),
            candidate.event_type,
            documentation_context,
            candidate.polarity,
            candidate.temporal_status,
            verification_status,
        )
    )
    return "evt_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _qualifier_id(event_id: str, qualifier_type: str, raw_start: int, raw_end: int) -> str:
    key = f"{event_id}|{qualifier_type}|{raw_start}|{raw_end}"
    return "qlf_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _display_text(evidence: str, qualifiers: list[ClinicalQualifier]) -> str:
    values = [qualifier.raw_value for qualifier in qualifiers if qualifier.raw_value not in evidence]
    return " ".join([evidence, *dict.fromkeys(values)]).strip()


def _atomic_display_text(
    evidence: str,
    qualifiers: Sequence[ClinicalQualifier],
    documentation_context: DocumentationContext,
    *,
    concept: str = "",
    claim_quote: str = "",
    polarity: str = "affirmed",
) -> str:
    """Render one event from its atomic mention, never from a composite claim."""

    atomic_evidence = _restore_assertion_cue(evidence, claim_quote, polarity)
    atomic_evidence = _complete_atomic_evidence(atomic_evidence, concept, claim_quote)
    atomic = _display_text(atomic_evidence, list(qualifiers))
    completed, _ = _complete_claim_subject(atomic, documentation_context)
    normalized, _ = _normalize_claim_surface(completed, qualifiers)
    return normalized


_ATOMIC_SURFACE_BOUNDARY_RE = re.compile(
    r"[.!?;,\n]|\b(?:và|với|kèm|hay|hoặc|nhưng|còn|tuy nhiên)\b",
    re.IGNORECASE,
)
_ATOMIC_SUBJECT_PREFIX_RE = re.compile(
    r"(?:(?:niêm mạc|vùng|phần|cả hai bên|hai bên|bên trái|bên phải)\s+)$",
    re.IGNORECASE,
)


def _complete_atomic_evidence(evidence: str, concept: str, claim_quote: str) -> str:
    """Join a predicate-only mention to its exact clinical object in one source member."""

    evidence = evidence.strip(" \t\r\n,;:")
    concept = concept.strip(" \t\r\n,;:")
    claim = claim_quote.strip(" \t\r\n")
    if not evidence or not concept or not claim:
        return evidence
    if re.search(re.escape(concept), evidence, re.IGNORECASE):
        return evidence

    evidence_matches = list(re.finditer(re.escape(evidence), claim, re.IGNORECASE))
    concept_matches = list(re.finditer(re.escape(concept), claim, re.IGNORECASE))
    if len(evidence_matches) != 1 or len(concept_matches) != 1:
        return evidence
    evidence_match = evidence_matches[0]
    concept_match = concept_matches[0]
    if evidence_match.start() < concept_match.end() and concept_match.start() < evidence_match.end():
        return evidence

    start = min(evidence_match.start(), concept_match.start())
    end = max(evidence_match.end(), concept_match.end())
    exact_member = claim[start:end]
    if len(exact_member) > 160 or _ATOMIC_SURFACE_BOUNDARY_RE.search(exact_member):
        return evidence

    if concept_match.start() < evidence_match.start():
        prefix = _ATOMIC_SUBJECT_PREFIX_RE.search(claim[: concept_match.start()])
        if prefix is not None:
            start = prefix.start()
    return claim[start:end].strip(" \t\r\n,;:") or evidence


def _restore_assertion_cue(evidence: str, claim_quote: str, polarity: str) -> str:
    """Restore one adjacent source cue when minimal evidence omitted it."""

    if polarity not in {"negated", "uncertain"}:
        return evidence
    evidence_match = _safe_quote_match(evidence, claim_quote)
    if not isinstance(evidence_match, _QuoteMatch):
        return evidence
    if polarity == "negated":
        cue_pattern = re.compile(r"\b(?:không|chưa|chẳng|phủ nhận|âm tính)\b", re.IGNORECASE)
    else:
        cue_pattern = re.compile(
            r"\b(?:có thể|có lẽ|dường như|hình như|nghi(?: ngờ)?|chưa rõ|"
            r"không chắc|không rõ|chưa xác định|không loại trừ|khả năng)\b",
            re.IGNORECASE,
        )
    if cue_pattern.search(evidence):
        return evidence
    prefix = claim_quote[: evidence_match.start]
    cues = list(cue_pattern.finditer(prefix))
    if not cues or prefix[cues[-1].end() :].strip(" ,;:"):
        return evidence
    return f"{cues[-1].group(0)} {evidence}"


def _resolve_shared_qualifier_scope(
    events: Sequence[ClinicalEvent],
    raw_transcript: str,
) -> list[ClinicalEvent]:
    """Distribute safe shared qualifiers across one explicit coordination scope."""

    selected = list(events)
    shareable_sources = [
        (event, qualifier)
        for event in selected
        for qualifier in event.qualifiers
        if event.event_type in {"symptom", "condition", "patient_belief"}
        and qualifier.type in {"duration", "acuity"}
        and qualifier.source_span is not None
        and event.evidence[0].mention_span is not None
    ]
    for index, target in enumerate(selected):
        if target.event_type not in {"symptom", "condition", "patient_belief"}:
            continue
        target_evidence = target.evidence[0]
        target_span = target_evidence.mention_span
        if target_span is None:
            continue
        for source, qualifier in shareable_sources:
            if any(item.type == qualifier.type for item in target.qualifiers):
                continue
            if source.event_id == target.event_id or source.evidence[0].turn_index != target_evidence.turn_index:
                continue
            if source.event_type != target.event_type and {
                source.event_type,
                target.event_type,
            } != {"symptom", "patient_belief"}:
                continue
            source_span = source.evidence[0].mention_span
            qualifier_span = qualifier.source_span
            if source_span is None or qualifier_span is None:
                continue
            event_left = min(target_span.start, source_span.start)
            event_right = max(target_span.end, source_span.end)
            scope_left = min(event_left, qualifier_span.start)
            scope_right = max(event_right, qualifier_span.end)
            scope = raw_transcript[scope_left:scope_right]
            between_events = raw_transcript[
                min(target_span.end, source_span.end) : max(target_span.start, source_span.start)
            ]
            if re.search(r"[.!?;\n]|\b(?:nhưng|tuy nhiên|còn)\b", scope, re.I):
                continue
            if re.search(r"\b(?:với|và|kèm|hay)\b|,", between_events, re.I) is None:
                continue
            intervening_events = [
                event
                for event in selected
                if event.event_id not in {source.event_id, target.event_id}
                and event.evidence[0].turn_index == target_evidence.turn_index
                and event.evidence[0].mention_span is not None
                and event_left < event.evidence[0].mention_span.start < event_right
                and event.event_type not in {"symptom", "condition", "patient_belief"}
            ]
            if intervening_events:
                continue
            shared = qualifier.model_copy(
                update={
                    "qualifier_id": _qualifier_id(
                        target.event_id,
                        qualifier.type,
                        qualifier_span.start,
                        qualifier_span.end,
                    )
                }
            )
            qualifiers = _deduplicate_qualifiers([*target.qualifiers, shared])
            display_text, _ = _normalize_claim_surface(
                _display_text(target.display_text, [shared]),
                [shared],
            )
            selected[index] = target.model_copy(
                update={
                    "qualifiers": qualifiers,
                    "display_text": display_text,
                }
            )
            break
    return _resolve_medication_administration_scope(selected, raw_transcript)


_ADMINISTRATION_FREQUENCY_RE = re.compile(
    r"\b(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|\d+)\s+"
    r"lần(?:\s+(?:mỗi|một)\s+)?(?:ngày|tuần|tháng)?\b|"
    r"\b(?:mỗi ngày|hàng ngày|khi cần)\b",
    re.I,
)


def _resolve_medication_administration_scope(
    events: Sequence[ClinicalEvent],
    raw_transcript: str,
) -> list[ClinicalEvent]:
    """Attach an anaphoric administration frequency to the nearest medication."""

    selected = list(events)
    medication_mentions: list[tuple[int, ClinicalEvent, SourceSpan]] = []
    for index, event in enumerate(selected):
        if event.event_type != "medication" or any(item.type == "frequency" for item in event.qualifiers):
            continue
        for evidence in event.evidence:
            if evidence.mention_span is not None:
                medication_mentions.append((index, event, evidence.mention_span))

    assigned: set[int] = set()
    for frequency_match in _ADMINISTRATION_FREQUENCY_RE.finditer(raw_transcript):
        candidates: list[tuple[int, int, ClinicalEvent, SourceSpan]] = []
        for index, event, mention_span in medication_mentions:
            if index in assigned or mention_span.end > frequency_match.start():
                continue
            gap = raw_transcript[mention_span.end : frequency_match.start()]
            if len(gap) > 160 or re.search(r"[.!?;\n]|\b(?:nhưng|tuy nhiên|còn)\b", gap, re.I):
                continue
            if re.search(r"\b(?:uống|dùng|bôi|tiêm|hít)\b", gap, re.I) is None:
                continue
            candidates.append((frequency_match.start() - mention_span.end, index, event, mention_span))
        if not candidates:
            continue
        candidates.sort(key=lambda item: (item[0], item[1]))
        if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            continue
        _, index, event, _ = candidates[0]
        raw_start, raw_end = frequency_match.span()
        raw_value = raw_transcript[raw_start:raw_end]
        normalized, normalization_status = normalize_qualifier("frequency", raw_value)
        qualifier = ClinicalQualifier(
            qualifier_id=_qualifier_id(event.event_id, "frequency", raw_start, raw_end),
            type="frequency",
            raw_value=raw_value,
            normalized=normalized,
            source_span=SourceSpan(start=raw_start, end=raw_end),
            normalization_status=normalization_status,
        )
        qualifiers = _deduplicate_qualifiers([*event.qualifiers, qualifier])
        display_text, _ = _normalize_claim_surface(
            _display_text(event.display_text, [qualifier]),
            [qualifier],
        )
        selected[index] = event.model_copy(update={"qualifiers": qualifiers, "display_text": display_text})
        assigned.add(index)
    return selected


def _distribute_shared_duration(
    events: Sequence[ClinicalEvent],
    raw_transcript: str,
) -> list[ClinicalEvent]:
    """Backward-compatible alias for callers/tests from extraction 2.3."""

    return _resolve_shared_qualifier_scope(events, raw_transcript)


_CLINICAL_STATE_RE = re.compile(
    r"\b(?:dau|sot|ho|kho tho|hut hoi|tho kho khe|met|te|ngua|chong mat|ngat|suyt ngat|buon non|non|o chua|day bung|tieu chay|"
    r"tao bon|sung|chay (?:dich|nuoc)|loet|vet thuong|phat ban|di ung|viem|nhiem|red|"
    r"benh (?:tim|than|phoi|mach|gan|gout)|"
    r"chan doan|mo mau|cholesterol|benh nao|"
    r"cough|fever|afebrile|pain|dyspnea|shortness of breath|bronchitis|pharyngitis|"
    r"hen|tieu duong|huyet ap|duong huyet|mach|nhiet do|can nang|mat ngu|an kem|"
    r"yeu|liet|khoi|het|do hon|nang hon|on dinh|bat thuong|am tinh|duong tinh|"
    r"ruou|thuoc la|mang thai|kinh nguyet|chan thuong|gay|rach|phu(?: ne)?|tieng ran|"
    r"tieng thoi|gian tinh mach|phau thuat|cat|dat stent|nhap vien)\b"
)
_NONSPECIFIC_COURSE_RE = re.compile(r"\b(?:khoi|het|do hon|nang hon|on dinh|tot hon)\b")
_OBSERVATION_RE = re.compile(
    r"\b(?:kham|ghi nhan|quan sat|do duoc|ket qua|xet nghiem|x quang|sieu am|ct|mri|"
    r"mach|nhiet do|huyet ap|spo2|bmi|kg|cm|mmhg|mg dl|do c|afebrile|normal|negative)\b|\d"
)
_MEDICATION_RE = re.compile(
    r"\b(?:thuoc|don|ke|cho|dung|uong|tiem|boi|xit|nho|truyen|vien|lieu|mg|ml|mcg|"
    r"may xong khi|binh hit|insulin|paracetamol|ibuprofen|aspirin|khang sinh|"
    r"medicine|medication|take|prescribe)\b"
)
_ACTION_VERB_RE = re.compile(
    r"\b(?:kham|chup|xet nghiem|sieu am|do|kiem tra|danh gia|theo doi|tai kham|hen|"
    r"gap lai|gioi thieu|chuyen|dieu tri|cham soc|tap|nghi|chuom|rua|thay bang|"
    r"thuc hien|tien hanh|loai bo|cat bo|lay|ke|khuyen nghi|"
    r"ngung|bat dau|tiep tuc|tang|giam|dung|uong|tiem|boi|xit|chuom|follow up|"
    r"test|image|refer|treat)\b"
)
_ACTION_OBJECT_RE = re.compile(
    r"\b(?:x quang|mau|nuoc tieu|huyet ap|duong huyet|vet thuong|vet loet|"
    r"chan|tay|vai|dau goi|nguc|bung|phoi|tim|thuoc|lieu|vat ly tri lieu|"
    r"mo hoai tu|giay phau thuat|collagenase|bang vo trung|mui tiem|cot song|"
    r"abi|chi so|dinh duong|che do an|thu thuat|lanh|"
    r"bac si|chuyen khoa|chuyen gia|tuan|thang|ngay|kham|da|xet nghiem|clinic|doctor|week|month|day|"
    r"blood|urine|chest|medicine|medication|follow up)\b|\d"
)
_GENERIC_DISCOURSE_RE = re.compile(
    r"^(?:benh nhan (?:cho biet )?)?(?:cam on(?: bac si)?|xin loi|"
    r"nghe co ve (?:tuyet|hop ly)|cau tra loi tot|rat vui duoc gap|"
    r"duoc|okay|ok|vang|uhm|um|co|khong)$"
)


def _looks_non_clinical_fragment(candidate: CandidateClinicalEvent, claim: str) -> bool:
    """Apply a conservative event-type contract instead of case-specific phrases."""

    folded = _fold_for_key(claim)
    evidence_folded = _fold_for_key(candidate.evidence_quote)
    content = f"{folded} {evidence_folded}"
    has_clinical_state = bool(
        _CLINICAL_STATE_RE.search(content)
        or re.search(r"\bđỏ\b", f"{claim} {candidate.evidence_quote}", flags=re.IGNORECASE)
    )
    if "?" in candidate.claim_quote:
        return False
    if _GENERIC_DISCOURSE_RE.fullmatch(folded):
        return True
    if re.search(r"\b(?:con cho|con meo|thu cung)\b", folded) and not re.search(
        r"\b(?:di ung|can|cao|gay|lam benh nhan)\b", folded
    ):
        return True
    if re.fullmatch(
        r"(?:benh nhan )?(?:co le )?khoang (?:vai|mot|hai|ba|bon|nam|sau|bay|tam|chin|muoi|\d+) "
        r"(?:gio|ngay|tuan|thang|nam)",
        folded,
    ):
        return True
    if re.fullmatch(
        r"(?:benh nhan )?(?:cho biet )?(?:do|day) la (?:ban )?"
        r"(?:chan|tay|vai|dau goi)(?: (?:ben )?(?:phai|trai))?(?: cua benh nhan)?",
        folded,
    ):
        return True

    if candidate.event_type == "patient_belief":
        specific_content = _NONSPECIFIC_COURSE_RE.sub(" ", content)
        if _CLINICAL_STATE_RE.search(specific_content) is None:
            return True

    if candidate.event_type in {"symptom", "condition", "history", "patient_belief"}:
        return not has_clinical_state
    if candidate.event_type == "observation":
        return _OBSERVATION_RE.search(content) is None and not has_clinical_state
    if candidate.event_type == "medication":
        if re.fullmatch(
            r"(?:một số |các |loại )?(?:thuốc|medicine|medication)",
            evidence_folded,
        ):
            return True
        if _MEDICATION_RE.search(content) is not None:
            return False
        medication_tokens = [
            token
            for token in _fold_words(candidate.evidence_quote)
            if len(token) >= 4 and token not in {"benh", "nhan", "thuoc", "dieu", "tri"}
        ]
        return not medication_tokens
    if candidate.event_type in {"investigation", "care_action"}:
        return _ACTION_VERB_RE.search(content) is None or _ACTION_OBJECT_RE.search(content) is None
    if candidate.event_type == "allergy":
        return re.search(r"\b(?:di ung|phan ung|soc phan ve)\b", content) is None
    return False


def _merge_duplicate_events(
    events: Sequence[ClinicalEvent],
) -> tuple[list[ClinicalEvent], list[EventExtractionIssue]]:
    selected: list[ClinicalEvent] = []
    issues: list[EventExtractionIssue] = []
    for event in sorted(events, key=_event_sort_key):
        duplicate_index = next(
            (index for index, existing in enumerate(selected) if _events_are_near_duplicates(existing, event)),
            None,
        )
        if duplicate_index is None:
            selected.append(event)
            continue

        existing = selected[duplicate_index]
        richer = max(
            (existing, event),
            key=lambda item: (len(_fold_words(item.display_text)), -_event_turn(item)),
        )
        merged_evidence = _deduplicate_evidence([*existing.evidence, *event.evidence])
        merged_qualifiers = _deduplicate_qualifiers([*existing.qualifiers, *event.qualifiers])
        merged_modifiers = _deduplicate_modifiers([*existing.modifiers, *event.modifiers])
        selected[duplicate_index] = richer.model_copy(
            update={
                "evidence": merged_evidence,
                "qualifiers": merged_qualifiers,
                "modifiers": merged_modifiers,
            }
        )
        issues.append(
            _issue(
                event_index=None,
                turn_index=_event_turn(event),
                event_id=event.event_id,
                raw_quote=event.display_text,
                issue_type="duplicate_event",
                critical=False,
                message="Claim lặp trong cửa sổ hai lượt; giữ bản đầy đủ hơn và hợp nhất evidence.",
            )
        )
    return selected, issues


def _events_are_near_duplicates(left: ClinicalEvent, right: ClinicalEvent) -> bool:
    if (
        left.event_type,
        left.documentation_context,
        left.polarity,
        left.temporal_status,
    ) != (
        right.event_type,
        right.documentation_context,
        right.polarity,
        right.temporal_status,
    ):
        return False
    return (
        canonicalize_concept(left.concept, left.event_type).casefold()
        == canonicalize_concept(right.concept, right.event_type).casefold()
    )


def _deduplicate_qualifiers(qualifiers: Sequence[ClinicalQualifier]) -> list[ClinicalQualifier]:
    selected: dict[tuple[str, int | None, int | None, str], ClinicalQualifier] = {}
    for qualifier in qualifiers:
        span = qualifier.source_span
        selected.setdefault(
            (
                qualifier.type,
                span.start if span else None,
                span.end if span else None,
                qualifier.raw_value.casefold(),
            ),
            qualifier,
        )
    return list(selected.values())


def _deduplicate_modifiers(modifiers):
    selected = {}
    for modifier in modifiers:
        span = modifier.source_span
        selected.setdefault(
            (
                modifier.type,
                span.start if span else None,
                span.end if span else None,
                modifier.raw_value.casefold(),
            ),
            modifier,
        )
    return list(selected.values())


def _semantic_words(text: str) -> list[str]:
    ignored = {
        "benh",
        "nhan",
        "bac",
        "si",
        "kham",
        "ghi",
        "nhan",
        "danh",
        "gia",
        "du",
        "kien",
        "toi",
        "co",
        "la",
        "va",
    }
    return [word for word in _fold_words(text) if len(word) > 1 and word not in ignored]


def _fold_words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", _fold_for_key(text), flags=re.UNICODE)


def _fold_for_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return " ".join(
        re.sub(
            r"[^\w\s]",
            " ",
            "".join(char for char in decomposed if unicodedata.category(char) != "Mn").replace("đ", "d"),
        ).split()
    )


def _event_turn(event: ClinicalEvent) -> int:
    return event.evidence[0].turn_index


def _span_distance(start_a: int, end_a: int, start_b: int, end_b: int) -> int:
    if start_b >= end_a:
        return start_b - end_a
    if start_a >= end_b:
        return start_a - end_b
    return 0


def _event_sort_key(event: ClinicalEvent) -> tuple[int, int, str]:
    evidence = event.evidence[0]
    return evidence.turn_index, evidence.mention_span.start if evidence.mention_span else 0, event.event_id


def _valid_span(start: int, end: int, raw_transcript: str) -> bool:
    return 0 <= start < end <= len(raw_transcript)


def _issue(
    event_index: int | None,
    turn_index: int | None,
    issue_type: str,
    message: str,
    *,
    event_id: str | None = None,
    raw_quote: str | None = None,
    critical: bool = True,
) -> EventExtractionIssue:
    return EventExtractionIssue(
        event_index=event_index,
        turn_index=turn_index,
        event_id=event_id,
        raw_quote=raw_quote,
        issue_type=issue_type,
        severity="critical" if critical else "warning",
        message=message,
    )


__all__ = ["resolve_and_ground_clinical_events"]
