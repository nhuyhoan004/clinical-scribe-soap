from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, TypeVar

from pydantic import BaseModel

from src.extraction.event_models import (
    CandidateClinicalEvent,
    CandidateEventsLLMOutput,
    CandidateQualifier,
    CandidateTurnExtraction,
    ClinicalEventsOutput,
    ClinicalTurnDecision,
    EventExtractionIssue,
    ProviderEventsLLMOutput,
    UnresolvedClinicalSpan,
)
from src.extraction.grounding import derive_condition_verification_status
from src.extraction.models import SourceSpan
from src.extraction.qualifiers import NOT_DECIMAL_SEPARATOR, qualifier_surface_is_valid
from src.transcript import TranscriptNormalizationResult

T = TypeVar("T", bound=BaseModel)

DEFAULT_BATCH_TURN_LIMIT = 24
MAX_TARGET_TURNS = 12
MAX_TARGET_CHARS = 800
MAX_ESTIMATED_CLAUSES = 12
MAX_RECOVERY_CLAUSES = 12
RECOVERY_RESERVE_SECONDS = 6.0
SOCIAL_OR_ADMIN_RE = re.compile(
    r"^(?:xin chào|chào(?: bác sĩ| anh| chị)?|cảm ơn(?: bác sĩ)?|tạm biệt|"
    r"vâng|dạ|được(?: rồi)?|okay|ok|ừ|ừm|tôi hiểu|tuyệt|không có gì|hẹn gặp lại)[.! ]*$",
    re.IGNORECASE,
)
CLINICAL_CUE_RE = re.compile(
    r"\b(?:đau|sốt|ho|khó thở|hụt hơi|buồn nôn|nôn|ợ chua|đầy bụng|sưng|tê|ngứa|"
    r"chóng mặt|ngất|viêm|nhiễm|vết thương|vết loét|phồng rộp|phát ban|dị ứng|hen|"
    r"tiểu đường|thuốc|liều|xét nghiệm|kiểm tra|chụp|khám|huyết áp|đường huyết|"
    r"bão hòa|(?<!tim )mạch|nhịp tim|nhịp thở|nhiệt độ|hoại tử|lộ xương|"
    r"đỏ xung quanh|viêm mô tế bào|tích tụ dịch|chảy máu|tiết dịch|"
    r"kê|uống|tiêm|bôi|ngừng|tái khám|theo dõi|giới thiệu)\b",
    re.IGNORECASE,
)
STRONG_ASSESSMENT_RE = re.compile(r"\b(?:chẩn đoán|đánh giá|phù hợp|nghĩ là|nghi)\b", re.I)
PLAN_RE = re.compile(
    r"\b(?:bắt đầu|tiếp tục|ngừng|kê|chỉ định|liều|thuốc|tiêm|xét nghiệm|chụp|"
    r"giới thiệu|thủ thuật|thực hiện|tiến hành|theo dõi|tái khám|quay lại|gặp lại|"
    r"phẫu thuật|khuyến nghị|kế hoạch|điều trị|tư vấn|khuyên)\b",
    re.I,
)
NEGATION_RE = re.compile(r"\b(?:không|chưa|phủ nhận|âm tính|không còn)\b", re.I)
NONFACTUAL_NEGATION_RE = re.compile(
    r"\b(?:chưa xác định|chưa rõ|không chắc|không rõ|không loại trừ)\b",
    re.I,
)
NON_ASSERTIVE_CLINICAL_RE = re.compile(
    r"^(?:xin lỗi vì|tôi rất vui vì|đừng nói với|"
    r"được rồi[, ]+(?:giờ )?(?:hãy )?để tôi (?:hỏi|kiểm tra|khám|thực hiện))\b",
    re.I,
)
EXAM_SCAFFOLD_RE = re.compile(
    r"^(?:(?:được rồi|bây giờ|giờ|tiếp theo)\s*[,;:]?\s*)?"
    r"(?:(?:hãy|vui lòng)\s+)?(?:(?:để tôi|tôi sẽ|chúng ta sẽ)\s+)?"
    r"(?:tiến hành|thực hiện|làm|bắt đầu)?\s*"
    r"(?:một\s+)?(?:kiểm tra|khám)(?:\s+(?:nhanh|thể chất|sơ bộ|lâm sàng))*\b"
    r"(?!.*\b(?:cho thấy|ghi nhận|phát hiện|bình thường|bất thường|dương tính|âm tính)\b).*$",
    re.IGNORECASE,
)
SHORT_ANSWER_CLINICAL_CONTEXT_RE = re.compile(
    r"\b(?:dị ứng|thuốc|liều|uống|dùng|tiêm|bôi|hít|tiền sử|đã từng|từng bị|"
    r"phẫu thuật|hút thuốc|rượu|bia|đau|sốt|ho|khó thở|hụt hơi|buồn nôn|nôn|"
    r"chóng mặt|ngất|sưng|tê|ngứa|phát ban|vết thương|bệnh|chẩn đoán|"
    r"huyết áp|đường huyết|nhiệt độ|xét nghiệm|chụp)\b",
    re.IGNORECASE,
)
SHORT_ANSWER_MEASUREMENT_QUESTION_RE = re.compile(
    r"\b(?:bao lâu|bao nhiêu|mấy\s+(?:ngày|tuần|tháng|năm|lần)|liều bao nhiêu)\b",
    re.IGNORECASE,
)
CODE_OWNED_SHORT_ANSWER_RE = re.compile(
    r"^(?:có|không|chưa|vâng|dạ|đúng|yes|no|not yet|"
    r"\d+(?:[.,]\d+)?(?:\s*(?:mg|mcg|g|ml|mmhg|%|°c|giờ|ngày|tuần|tháng|năm|lần))?|"
    r"(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)\s+"
    r"(?:giờ|ngày|tuần|tháng|năm|lần)|"
    r"bên trái|bên phải|trái|phải|hai bên|cả hai bên)$",
    re.IGNORECASE,
)


def _negation_count(text: str) -> int:
    """Count explicit factual negations without treating uncertainty as denial."""

    return len(NEGATION_RE.findall(NONFACTUAL_NEGATION_RE.sub("", text)))


@dataclass(frozen=True)
class TargetSlice:
    """One exact normalized source window carried end-to-end without re-search."""

    source_turn_index: int
    start: int
    end: int
    text: str

    def __post_init__(self) -> None:
        if self.start < 0 or self.end <= self.start or len(self.text) != self.end - self.start:
            raise ValueError("TargetSlice requires one non-empty exact source span")


@dataclass(frozen=True)
class _SourceAnchor:
    """A distinct clinical obligation identity owned by an exact source span."""

    start: int
    end: int
    text: str
    kind: str


@dataclass(frozen=True)
class _RequestBatch:
    targets: tuple[TargetSlice, ...]

    @property
    def turn_indices(self) -> tuple[int, ...]:
        return tuple(range(len(self.targets)))

    @property
    def target_texts(self) -> tuple[str, ...]:
        return tuple(target.text for target in self.targets)

    def text_by_index(self) -> dict[int, str]:
        return dict(zip(self.turn_indices, self.target_texts, strict=True))

    def chars(self) -> int:
        return sum(len(text) for text in self.target_texts)

    def source_by_index(self) -> dict[int, int]:
        return {index: target.source_turn_index for index, target in enumerate(self.targets)}

    def span_by_index(self) -> dict[int, tuple[int, int]]:
        return {index: (target.start, target.end) for index, target in enumerate(self.targets)}

    def source_indices(self) -> tuple[int, ...]:
        return tuple(target.source_turn_index for target in self.targets)


@dataclass
class CoverageObligation:
    turn_index: int
    clause_index: int
    scope_index: int
    start: int
    end: int
    text: str
    cue: str | None
    status: Literal["pending", "covered", "recovery_pending", "non_obligation", "unresolved"]
    mandatory: bool = False
    anchors: tuple[_SourceAnchor, ...] = ()
    uncovered_anchors: tuple[_SourceAnchor, ...] = ()
    initial_complete: bool = False
    recovery_selected: bool = False


def _merge_batch_turns(turns: Sequence[CandidateTurnExtraction]) -> list[CandidateTurnExtraction]:
    """Merge disjoint initial/recovery records without losing the richest coverage.

    Some small models expand non-contiguous input indices into a continuous
    sequence and emit empty records for turns owned by another batch. Keeping
    the record with the most extracted coverage prevents that empty placeholder
    from shadowing the dedicated long-turn extraction. Every retained event is
    still grounded and semantically validated afterward.
    """

    selected: dict[int, CandidateTurnExtraction] = {}
    for turn in turns:
        existing = selected.get(turn.turn_index)
        if existing is None:
            selected[turn.turn_index] = turn
            continue
        events = list(existing.events)
        seen_events = {
            (
                event.evidence_quote.casefold(),
                event.event_type,
                event.polarity,
                event.temporal_status,
            )
            for event in events
        }
        for event in turn.events:
            key = (
                event.evidence_quote.casefold(),
                event.event_type,
                event.polarity,
                event.temporal_status,
            )
            if key not in seen_events:
                seen_events.add(key)
                events.append(event)
        unresolved = list(dict.fromkeys([*existing.unresolved_quotes, *turn.unresolved_quotes]))
        selected[turn.turn_index] = CandidateTurnExtraction(
            turn_index=turn.turn_index,
            decision="facts" if events else ("unresolved" if unresolved else "no_fact"),
            events=events,
            unresolved_quotes=unresolved,
        )
    return [selected[index] for index in sorted(selected)]


def _materialize_sparse_turns(
    turns: Sequence[CandidateTurnExtraction],
    turn_count: int,
) -> list[CandidateTurnExtraction]:
    merged = {turn.turn_index: turn for turn in _merge_batch_turns(turns)}
    return [
        merged.get(index)
        or CandidateTurnExtraction(turn_index=index, decision="no_fact", events=[], unresolved_quotes=[])
        for index in range(turn_count)
    ]


def _safe_error_message(error: Exception, turn_indices: Sequence[int]) -> str:
    detail = " ".join(str(error).split())
    detail = re.sub(r"\b(?:sk|key)-[A-Za-z0-9_-]{8,}\b", "[redacted]", detail)
    detail = detail[:240]
    turns = ",".join(str(index) for index in turn_indices)
    suffix = f": {detail}" if detail else ""
    return f"Clinical-event batch failed ({type(error).__name__}; turns={turns}){suffix}"


def _estimated_clause_count(text: str) -> int:
    clauses = [
        part
        for part in re.split(
            rf"{NOT_DECIMAL_SEPARATOR}(?:[.!?;\n]+|,\s+(?=(?:nhưng|và|kèm|sau đó)\b))",
            text,
        )
        if part.strip()
    ]
    return max(1, len(clauses))


def _completion_budget(
    estimated_clinical_clause_count: int,
    *,
    minimal_contract: bool = False,
) -> int:
    if minimal_contract:
        return max(768, min(2_048, 384 + 140 * max(0, estimated_clinical_clause_count)))
    return max(1_024, min(4_096, 512 + 300 * max(0, estimated_clinical_clause_count)))


def _hydrate_provider_response(
    response: ProviderEventsLLMOutput,
    normalization: TranscriptNormalizationResult,
    *,
    target_text_by_index: dict[int, str] | None = None,
    source_turn_index_by_index: dict[int, int] | None = None,
    source_span_by_index: dict[int, tuple[int, int]] | None = None,
) -> CandidateEventsLLMOutput:
    """Expand the small v5 wire response with deterministic source semantics."""

    grouped_turns: dict[int, dict[str, list]] = {}
    for provider_turn in response.turns:
        provider_index = provider_turn.turn_index
        turn_index = (source_turn_index_by_index or {}).get(provider_index, provider_index)
        grouped = grouped_turns.setdefault(
            turn_index,
            {"events": [], "unresolved_quotes": []},
        )
        if turn_index < len(normalization.turns):
            source_turn = normalization.turns[turn_index]
            source_text, speaker = source_turn.text, source_turn.speaker
        else:
            source_text, speaker = "", "unknown"
        target_text = (target_text_by_index or {}).get(provider_index)
        target_span = (source_span_by_index or {}).get(provider_index)
        parsed_slice_qualifiers = _parse_slice_qualifiers(source_text, target_span)
        for provider_event in provider_turn.events:
            evidence_quote = _ground_provider_evidence_quote(
                source_text,
                provider_event.concept_quote,
                _trim_dangling_conjunction(provider_event.evidence_quote),
                provider_event.event_type,
                target_text,
                target_span,
            )
            claim_quote = _source_claim_quote(
                source_text,
                evidence_quote,
                target_text,
                target_span,
            )
            grouped["events"].append(
                CandidateClinicalEvent(
                    concept_quote=provider_event.concept_quote,
                    evidence_quote=evidence_quote,
                    claim_quote=claim_quote,
                    event_type=provider_event.event_type,
                    polarity=provider_event.polarity,
                    temporal_status=_derive_temporal_status(provider_event.event_type, claim_quote, speaker),
                    verification_status=_derive_verification_status(
                        provider_event.event_type,
                        provider_event.polarity,
                        speaker,
                        claim_quote,
                    ),
                    qualifiers=_qualifiers_for_hydrated_event(
                        provider_event.event_type,
                        claim_quote,
                        evidence_quote,
                        source_text,
                        parsed_slice_qualifiers,
                    ),
                    # Bounded anaphora and short-answer antecedents are inferred in grounding.
                    antecedent=None,
                )
            )
        grouped["unresolved_quotes"].extend(
            _ground_provider_unresolved_quote(source_text, quote, target_text, target_span)
            for quote in provider_turn.unresolved_quotes
        )

    turns: list[CandidateTurnExtraction] = []
    for turn_index, grouped in grouped_turns.items():
        turns.append(
            CandidateTurnExtraction(
                turn_index=turn_index,
                events=grouped["events"],
                unresolved_quotes=list(dict.fromkeys(grouped["unresolved_quotes"])),
            )
        )
    return CandidateEventsLLMOutput(turns=turns)


def _trim_dangling_conjunction(quote: str) -> str:
    """Remove a split-boundary conjunction while preserving the exact source core."""

    trimmed = re.sub(
        r"(?:[,;:]?\s+)(?:với|và|hay|kèm|nhưng|còn)\s*$",
        "",
        quote.strip(),
        flags=re.IGNORECASE,
    ).rstrip(" ,;:")
    return trimmed or quote.strip()


def _source_claim_quote(
    source_text: str,
    evidence_quote: str,
    target_text: str | None,
    target_span: tuple[int, int] | None = None,
) -> str:
    if target_text and target_span is not None:
        start, end = target_span
        bounded = source_text[start:end]
        evidence_matches = list(re.finditer(re.escape(evidence_quote), bounded, re.IGNORECASE))
        if len(evidence_matches) == 1:
            assertion_start, assertion_end = _bounded_assertion_span(
                bounded,
                evidence_matches[0].start(),
                evidence_matches[0].end(),
            )
            return source_text[start + assertion_start : start + assertion_end]
    matches = list(re.finditer(re.escape(evidence_quote), source_text, re.IGNORECASE))
    if len(matches) != 1:
        return evidence_quote
    target_atoms = [part.strip() for part in (target_text or "").splitlines() if part.strip()]
    containing_atoms = [atom for atom in target_atoms if re.search(re.escape(evidence_quote), atom, re.IGNORECASE)]
    if len(containing_atoms) == 1 and containing_atoms[0] in source_text:
        return containing_atoms[0]
    evidence = matches[0]
    for start, end, clause in _clause_spans(source_text):
        if start <= evidence.start() and evidence.end() <= end:
            return clause
    return evidence_quote


def _bounded_assertion_span(text: str, evidence_start: int, evidence_end: int) -> tuple[int, int]:
    """Keep an event inside its assessment/plan domain within one target slice."""

    boundaries = [0]
    for separator in re.finditer(rf"{NOT_DECIMAL_SEPARATOR},\s*", text):
        left = text[boundaries[-1] : separator.start()]
        right = text[separator.end() :]
        left_domain = _assertion_domain(left)
        right_domain = _assertion_domain(right)
        if left_domain and right_domain and left_domain != right_domain:
            boundaries.append(separator.end())
    boundaries.append(len(text))
    for start, end in zip(boundaries, boundaries[1:], strict=True):
        if start <= evidence_start and evidence_end <= end:
            raw = text[start:end]
            left_trim = len(raw) - len(raw.lstrip())
            right_trim = len(raw.rstrip())
            return start + left_trim, start + right_trim
    return 0, len(text)


def _assertion_domain(text: str) -> str | None:
    if PLAN_RE.search(text):
        return "plan"
    if STRONG_ASSESSMENT_RE.search(text):
        return "assessment"
    if re.search(r"\b(?:trước đây|tiền sử|đã từng|cách đây|năm trước|hồi đó)\b", text, re.I):
        return "history"
    return None


def _ground_provider_evidence_quote(
    source_text: str,
    concept_quote: str,
    evidence_quote: str,
    event_type: str,
    target_text: str | None,
    target_span: tuple[int, int] | None,
) -> str:
    """Repair only from exact anchors inside the request-local source slice."""

    if len(_composite_evidence_fragments(event_type, evidence_quote)) > 1:
        return evidence_quote
    if target_text is None or target_span is None:
        return evidence_quote
    slice_start, slice_end = target_span
    bounded = source_text[slice_start:slice_end]
    evidence_matches = list(re.finditer(re.escape(evidence_quote), bounded, re.IGNORECASE))
    if len(evidence_matches) == 1:
        match = evidence_matches[0]
        return bounded[match.start() : match.end()]
    concept_matches = list(re.finditer(re.escape(concept_quote), bounded, re.IGNORECASE))
    if len(concept_matches) != 1:
        return evidence_quote
    concept = concept_matches[0]
    start = concept.start()
    prefix = bounded[:start]
    cues = list(
        re.finditer(
            r"\b(?:không|chưa|chẳng|phủ nhận|âm tính|có thể|có lẽ|nghi(?: ngờ)?|"
            r"không chắc|không rõ|chưa xác định|không loại trừ)\b\s*",
            prefix,
            re.IGNORECASE,
        )
    )
    if cues:
        cue = cues[-1]
        between = prefix[cue.end() :]
        if not re.search(rf"{NOT_DECIMAL_SEPARATOR}(?:[.!?;\n]|\b(?:nhưng|tuy nhiên|còn)\b)", between, re.I):
            start = cue.start()
    return bounded[start : concept.end()].strip(" ,;:")


def _ground_provider_unresolved_quote(
    source_text: str,
    quote: str,
    target_text: str | None,
    target_span: tuple[int, int] | None,
) -> str:
    if target_text is None or target_span is None:
        return quote
    start, end = target_span
    bounded = source_text[start:end]
    matches = list(re.finditer(re.escape(quote), bounded, re.IGNORECASE))
    if len(matches) == 1:
        match = matches[0]
        return bounded[match.start() : match.end()]
    return quote


def _unique_source_window(source_text: str, start: int, end: int) -> str:
    """Return the smallest exact bounded window that identifies one repeated slice."""

    start = max(0, start)
    end = min(len(source_text), end)
    window = source_text[start:end].strip()
    if window and len(list(re.finditer(re.escape(window), source_text, re.IGNORECASE))) == 1:
        return window
    left, right = start, end
    for _ in range(8):
        previous = list(re.finditer(rf"{NOT_DECIMAL_SEPARATOR}[.!?;\n]\s*", source_text[:left]))
        following = re.search(rf"{NOT_DECIMAL_SEPARATOR}[.!?;\n]", source_text[right:])
        new_left = previous[-1].end() if previous else max(0, left - 48)
        new_right = right + following.end() if following else min(len(source_text), right + 48)
        if new_left == left and new_right == right:
            break
        left, right = new_left, new_right
        window = source_text[left:right].strip()
        if window and len(list(re.finditer(re.escape(window), source_text, re.IGNORECASE))) == 1:
            return window
    return source_text[start:end].strip() or source_text[start:end]


def _derive_temporal_status(event_type: str, claim_quote: str, speaker: str) -> str:
    text = " ".join(claim_quote.casefold().split())
    if re.search(r"\b(?:đã khỏi|đã hết|không còn|hết rồi|khỏi rồi|đã hồi phục)\b", text):
        return "resolved"
    if event_type in {"medication", "investigation", "care_action"} and (
        re.search(r"\b(?:sẽ|dự kiến|kế hoạch|chỉ định|hẹn|khuyên|khuyến nghị)\b", text) or PLAN_RE.search(text)
    ):
        return "planned"
    if event_type == "history" or re.search(
        r"\b(?:trước đây|tiền sử|đã từng|từng bị|cách đây|năm trước|hồi đó)\b", text
    ):
        return "historical"
    if event_type == "medication" and re.search(r"\b(?:đã dùng|đã uống|đã tiêm|từng dùng)\b", text):
        return "historical"
    return "active"


def _derive_verification_status(
    event_type: str,
    polarity: str,
    speaker: str,
    claim_quote: str,
) -> str | None:
    if event_type != "condition" or speaker != "doctor":
        return None
    return derive_condition_verification_status(polarity, claim_quote)


_COUNT = r"(?:\d+(?:[.,]\d+)?|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)"
_DURATION_RE = re.compile(
    rf"\b(?:khoảng\s+)?{_COUNT}(?:\s*(?:-|đến|tới)\s*{_COUNT})?\s+"
    r"(?:giờ|ngày|tuần|tháng|năm)\b",
    re.I,
)
_SEVERITY_RE = re.compile(r"\b(?:nhẹ|vừa|trung bình|nặng|dữ dội|\d+(?:[.,]\d+)?\s*/\s*10)\b", re.I)
_LATERALITY_RE = re.compile(r"\b(?:bên trái|bên phải|trái|phải|hai bên|cả hai bên)\b", re.I)
_ACUITY_RE = re.compile(r"\b(?:cấp tính|bán cấp|mạn tính|cấp|mạn)\b", re.I)
_BODY_SITE_RE = re.compile(
    r"\b(?:(?:vùng|phần)\s+)?(?:bụng(?:\s+(?:trên|dưới))?|thượng vị|khuỷu tay|"
    r"cánh tay|cẳng tay|cổ tay|bàn tay|ngón tay|đầu gối|cẳng chân|cổ chân|bàn chân|"
    r"ngón chân|ngực|lưng|đầu|mặt|mắt|tai|mũi|họng|cổ|vai|hông|đùi|chân)"
    r"(?:\s+(?:bên\s+)?(?:trái|phải))?\b",
    re.I,
)
_FREQUENCY_RE = re.compile(
    rf"\b(?:{_COUNT}\s+lần(?:\s+(?:mỗi|một)\s+)?(?:ngày|tuần|tháng)?|mỗi ngày|hàng ngày|khi cần)\b",
    re.I,
)

_QUALIFIER_PATTERNS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "symptom": (
        ("duration", _DURATION_RE),
        ("severity", _SEVERITY_RE),
        ("body_site", _BODY_SITE_RE),
        ("laterality", _LATERALITY_RE),
        ("acuity", _ACUITY_RE),
    ),
    "condition": (
        ("duration", _DURATION_RE),
        ("severity", _SEVERITY_RE),
        ("body_site", _BODY_SITE_RE),
        ("laterality", _LATERALITY_RE),
        ("acuity", _ACUITY_RE),
    ),
    "patient_belief": (
        ("duration", _DURATION_RE),
        ("severity", _SEVERITY_RE),
        ("body_site", _BODY_SITE_RE),
        ("laterality", _LATERALITY_RE),
    ),
    "observation": (
        ("value", re.compile(r"\b\d+(?:[.,/]\d+)?(?:\s+trên\s+\d+)?\b", re.I)),
        ("unit", re.compile(r"\b(?:mmhg|mg/dl|mmol/l|nhịp/phút|lần/phút|°c|%)\b", re.I)),
        ("body_site", _BODY_SITE_RE),
        ("laterality", _LATERALITY_RE),
    ),
    "medication": (
        ("dose", re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|g|ml|miligam|microgam|mililit)\b", re.I)),
        ("route", re.compile(r"\b(?:đường uống|uống|tiêm|bôi|hít)\b", re.I)),
        ("frequency", _FREQUENCY_RE),
        ("duration", re.compile(rf"\b(?:trong\s+)?{_COUNT}\s+(?:ngày|tuần|tháng)\b", re.I)),
    ),
    "allergy": (("severity", _SEVERITY_RE),),
    "investigation": (("body_site", _BODY_SITE_RE), ("laterality", _LATERALITY_RE)),
    "care_action": (
        ("followup_interval", re.compile(rf"\b(?:sau|trong)\s+{_COUNT}\s+(?:ngày|tuần|tháng|năm)\b", re.I)),
        ("frequency", _FREQUENCY_RE),
    ),
    "history": (
        ("onset", re.compile(rf"\b(?:khoảng\s+)?{_COUNT}\s+năm\s+trước\b", re.I)),
        ("course", re.compile(r"\b(?:đã khỏi|đã hết|không còn|khỏi rồi)\b", re.I)),
    ),
}


def _parse_slice_qualifiers(
    source_text: str,
    target_span: tuple[int, int] | None,
) -> tuple[CandidateQualifier, ...]:
    """Parse all qualifier spans once inside one exact request-local source slice."""

    start, end = target_span or (0, len(source_text))
    bounded = source_text[start:end]
    patterns: dict[tuple[str, str, int], re.Pattern[str]] = {}
    for event_patterns in _QUALIFIER_PATTERNS.values():
        for kind, pattern in event_patterns:
            patterns[(kind, pattern.pattern, pattern.flags)] = pattern
    parsed: list[CandidateQualifier] = []
    seen: set[tuple[str, int, int]] = set()
    for (kind, _, _), pattern in patterns.items():
        for match in pattern.finditer(bounded):
            absolute_start = start + match.start()
            absolute_end = start + match.end()
            if not qualifier_surface_is_valid(kind, source_text, absolute_start, absolute_end):
                continue
            key = (kind, absolute_start, absolute_end)
            if key in seen:
                continue
            seen.add(key)
            parsed.append(
                CandidateQualifier(
                    kind=kind,
                    quote=source_text[absolute_start:absolute_end],
                    source_start=absolute_start,
                    source_end=absolute_end,
                )
            )
    return tuple(sorted(parsed, key=lambda item: (item.source_start or 0, item.source_end or 0, item.kind)))


def _qualifiers_for_hydrated_event(
    event_type: str,
    claim_quote: str,
    evidence_quote: str,
    source_text: str,
    parsed: Sequence[CandidateQualifier],
) -> list[CandidateQualifier]:
    allowed = {kind for kind, _ in _QUALIFIER_PATTERNS.get(event_type, ())}
    claim_matches = list(re.finditer(re.escape(claim_quote), source_text, re.IGNORECASE))
    claim_span = claim_matches[0].span() if len(claim_matches) == 1 else None
    selected: list[CandidateQualifier] = []
    for qualifier in parsed:
        if qualifier.kind not in allowed or qualifier.source_start is None or qualifier.source_end is None:
            continue
        if claim_span is not None and not (
            claim_span[0] <= qualifier.source_start and qualifier.source_end <= claim_span[1]
        ):
            continue
        if claim_span is not None and not _qualifier_is_in_event_scope(
            claim_quote,
            evidence_quote,
            qualifier.source_start - claim_span[0],
            qualifier.source_end - claim_span[0],
        ):
            continue
        selected.append(qualifier)
    return selected


def _extract_candidate_qualifiers(
    event_type: str,
    claim_quote: str,
    *,
    evidence_quote: str | None = None,
) -> list[CandidateQualifier]:
    qualifiers: list[CandidateQualifier] = []
    seen: set[tuple[str, str]] = set()
    for kind, pattern in _QUALIFIER_PATTERNS.get(event_type, ()):
        for match in pattern.finditer(claim_quote):
            if not qualifier_surface_is_valid(kind, claim_quote, match.start(), match.end()):
                continue
            if evidence_quote and not _qualifier_is_in_event_scope(
                claim_quote,
                evidence_quote,
                match.start(),
                match.end(),
            ):
                continue
            quote = match.group(0)
            key = (kind, quote.casefold())
            if key not in seen:
                seen.add(key)
                qualifiers.append(CandidateQualifier(kind=kind, quote=quote))
    return qualifiers


def _qualifier_is_in_event_scope(
    claim_quote: str,
    evidence_quote: str,
    qualifier_start: int,
    qualifier_end: int,
) -> bool:
    """Keep a qualifier local to one atomic evidence span."""

    evidence_matches = list(re.finditer(re.escape(evidence_quote), claim_quote, re.IGNORECASE))
    if len(evidence_matches) != 1:
        return evidence_quote.casefold() in claim_quote[qualifier_start:qualifier_end].casefold()
    evidence = evidence_matches[0]
    if qualifier_start < evidence.end() and qualifier_end > evidence.start():
        return True
    if evidence.end() <= qualifier_start:
        gap = claim_quote[evidence.end() : qualifier_start]
    else:
        gap = claim_quote[qualifier_end : evidence.start()]
    if len(gap) > 96 or re.search(rf"{NOT_DECIMAL_SEPARATOR}[.!?;,\n]", gap):
        return False
    if re.search(r"\b(?:và|với|kèm|hay|hoặc|nhưng|còn|tuy nhiên)\b", gap, re.IGNORECASE):
        return False
    if CLINICAL_CUE_RE.search(gap) or STRONG_ASSESSMENT_RE.search(gap) or PLAN_RE.search(gap):
        return False
    return True


def _split_target_text(text: str, limit: int) -> list[str]:
    """Split at sentence boundaries; never cut a shared negation at a comma."""

    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    start = 0
    while len(text) - start > limit:
        window = text[start : start + limit + 1]
        boundaries = [match.end() for match in re.finditer(r"[.!?;]+(?:\s+|$)|\n+", window, re.I)]
        end = start + (boundaries[-1] if boundaries else limit)
        if end <= start:
            end = start + limit
        piece = text[start:end].strip()
        if piece:
            pieces.append(piece)
        start = end
        while start < len(text) and text[start].isspace():
            start += 1
    tail = text[start:].strip()
    if tail:
        pieces.append(tail)
    return pieces or [text]


def _split_target_span(
    source_text: str,
    start: int,
    end: int,
    limit: int,
) -> list[tuple[int, int, str]]:
    """Split a normalized source span while preserving exact turn-relative offsets."""

    bounded = source_text[start:end]
    if len(bounded) <= limit:
        return [(start, end, bounded)]
    spans: list[tuple[int, int, str]] = []
    cursor = 0
    for part in _split_target_text(bounded, limit):
        match = re.search(re.escape(part), bounded[cursor:])
        if match is None:
            continue
        local_start = cursor + match.start()
        local_end = cursor + match.end()
        spans.append((start + local_start, start + local_end, bounded[local_start:local_end]))
        cursor = local_end
    return spans or [(start, end, bounded)]


def _clause_spans(text: str) -> list[tuple[int, int, str]]:
    boundaries = list(
        re.finditer(
            r"[.!?;]+(?:\s+|$)|\n+",
            text,
            re.IGNORECASE,
        )
    )
    spans: list[tuple[int, int, str]] = []
    start = 0
    for boundary in boundaries:
        end = boundary.end()
        raw = text[start:end]
        left = len(raw) - len(raw.lstrip())
        right = len(raw.rstrip())
        if right > left:
            spans.append((start + left, start + right, raw[left:right]))
        start = end
    raw = text[start:]
    left = len(raw) - len(raw.lstrip())
    right = len(raw.rstrip())
    if right > left:
        spans.append((start + left, start + right, raw[left:right]))
    return spans or [(0, len(text), text)]


def _clinical_cue_kind(text: str, *, short_answer: bool) -> str | None:
    if short_answer:
        return "short_answer"
    if _is_pure_question(text.strip()) or NON_ASSERTIVE_CLINICAL_RE.search(text.strip()) or _is_exam_scaffolding(text):
        return None
    if re.search(
        r"\b\d+(?:[.,/]\d+)*\s*(?:mg|ml|mcg|g|mmhg|mg/dl|mmol/l|%|°c|"
        r"lần|ngày|tuần|tháng|năm)\b",
        text,
        re.I,
    ):
        return "numeric"
    if CLINICAL_CUE_RE.search(text) is None:
        return None
    if _negation_count(text):
        return "negation"
    if STRONG_ASSESSMENT_RE.search(text):
        return "assessment"
    if PLAN_RE.search(text):
        return "plan"
    if re.search(r"\b(?:trước đây|tiền sử|đã từng|cách đây|năm trước|hồi đó)\b", text, re.I):
        return "history"
    return "clinical_clause" if CLINICAL_CUE_RE.search(text) else None


def _is_complete_clinical_obligation(
    text: str,
    cue: str | None,
    *,
    model_recognized: bool = False,
) -> bool:
    """Require a grounded clinical predicate/object, not merely a cue token."""

    if cue is None:
        return False
    compact = " ".join(text.strip(" \t\r\n.,;:!?").split())
    if not compact or _is_pure_question(text.strip()) or _is_exam_scaffolding(compact):
        return False
    if re.match(r"^(?:về|đối với|còn về|nói về)\b", compact, re.I) and not re.search(
        r"\b(?:có|bị|là|đang|đã|sẽ|không|chưa|ghi nhận|chẩn đoán|kê|chỉ định|"
        r"theo dõi|tái khám|đo được|cho thấy)\b",
        compact,
        re.I,
    ):
        return False
    if re.search(r"\b(?:không thích|không muốn|ngại|ghét)\s+(?:đi\s+)?khám\b", compact, re.I):
        other_anchors = [name for _, _, name in _clinical_anchor_matches(compact) if name != "investigation"]
        if not other_anchors:
            return False
    if len(compact.split()) <= 2 and re.search(
        r"\b(?:bôi lên|bôi vào|chụp|kiểm tra|thuốc|đi khám)\b$",
        compact,
        re.I,
    ):
        return False
    if compact.casefold() in {"thuốc", "về thuốc", "về bệnh tiểu đường", "bây giờ chụp"}:
        return False
    if re.search(
        r"\b(?:và|với|kèm|hay|hoặc|tiếp tục|tăng liều|giảm liều|"
        r"chỉ định|kê đơn|bôi lên|bôi vào)$",
        compact,
        re.I,
    ):
        return False
    if re.fullmatch(
        r"(?:bây giờ\s*,?\s*)?(?:xét nghiệm|chụp|thuốc|liều|huyết áp|"
        r"chế độ ăn uống)(?:\s+(?:đó|này|của bạn|của bệnh nhân))?",
        compact,
        re.I,
    ):
        return False
    if re.search(
        r"\b(?:tôi biết|tin tốt là|tôi muốn tạm dừng|"
        r"có bất kỳ câu hỏi|có nghĩa là)\b",
        compact,
        re.I,
    ) and not re.search(r"\b(?:chẩn đoán|chỉ định|kê|tái khám)\b", compact, re.I):
        return False
    if re.search(r"\b(?:sẽ không|có thể không)\s+đau\b", compact, re.I):
        return False
    if re.search(r"\b(?:đúng không|phải không|có đau không)\s*$", compact, re.I):
        return False
    if re.match(r"^(?:hy vọng|mong rằng)\b", compact, re.I):
        return False
    if (
        re.search(r"\b(?:gặp lại|tái khám)\b", compact, re.I)
        and re.search(
            rf"\b(?:sau|trong)\s+{_COUNT}\s+(?:ngày|tuần|tháng|năm)\b",
            compact,
            re.I,
        )
        is None
        and re.search(r"\b(?:lần sau|khi nào cần)\b", compact, re.I)
    ):
        return False
    if re.fullmatch(
        r"(?:bạn|bệnh nhân|anh|chị|cô|chú)?\s*(?:có thể\s+)?"
        r"(?:uống|dùng|bôi|tiêm|hít)\s+(?:(?:một|hai|ba|bốn|năm|sáu|"
        r"bảy|tám|chín|mười|\d+)\s+)?lần(?:\s+(?:mỗi|một)\s+)?"
        r"(?:ngày|tuần|tháng)?",
        compact,
        re.I,
    ):
        return False
    # Ordinary symptoms/findings stay visible to the model, but they only
    # become release-critical after the model recognizes an event or an
    # unresolved span.  Closed regex recall must not manufacture obligations.
    if cue == "clinical_clause":
        return model_recognized and bool(_clinical_anchor_matches(compact))
    return bool(_clinical_anchor_matches(compact) or cue in {"assessment", "history", "numeric"})


def _build_clause_ledger(
    normalization: TranscriptNormalizationResult,
    target_indices: set[int],
) -> list[CoverageObligation]:
    ledger: list[CoverageObligation] = []
    for turn_index, turn in enumerate(normalization.turns):
        coarse_spans = _clause_spans(turn.text)
        for clause_index, (start, end, text) in enumerate(_clinical_atom_spans(turn.text)):
            # Simple clinical short answers are materialized before this ledger.
            # Other short answers remain model-visible but cannot become a
            # release-critical coverage failure merely because they are short.
            cue = _clinical_cue_kind(text, short_answer=False)
            anchors = _source_anchors(text, base_start=start, cue=cue)
            mandatory = _is_complete_clinical_obligation(text, cue) and any(
                anchor.kind != "visibility" for anchor in anchors
            )
            scope_index = next(
                (
                    index
                    for index, (scope_start, scope_end, _) in enumerate(coarse_spans)
                    if scope_start <= start and end <= scope_end
                ),
                clause_index,
            )
            ledger.append(
                CoverageObligation(
                    turn_index=turn_index,
                    clause_index=clause_index,
                    scope_index=scope_index,
                    start=start,
                    end=end,
                    text=text,
                    cue=cue,
                    anchors=anchors,
                    mandatory=mandatory,
                    status=(
                        "pending"
                        if turn_index in target_indices
                        and not _is_pure_question(text.strip())
                        and NON_ASSERTIVE_CLINICAL_RE.search(text.strip()) is None
                        else "non_obligation"
                    ),
                )
            )
    return ledger


def _mark_initial_batch_complete(
    ledger: Sequence[CoverageObligation],
    batch: _RequestBatch,
) -> None:
    """Record completion by exact slice, including sparse no-fact responses."""

    for clause in ledger:
        if clause.initial_complete:
            continue
        clause.initial_complete = any(
            target.source_turn_index == clause.turn_index and target.start <= clause.start and clause.end <= target.end
            for target in batch.targets
        )


def _same_source_text(left: str, right: str) -> bool:
    left_key = " ".join(left.casefold().strip(" .,;:!?").split())
    right_key = " ".join(right.casefold().strip(" .,;:!?").split())
    return bool(left_key and right_key and (left_key in right_key or right_key in left_key))


def _quote_covers_anchor(anchor: _SourceAnchor, quote: str) -> bool:
    """Reject predicate-only quotes when an occurrence owns a distinct object."""

    quote_key = " ".join(quote.casefold().strip(" .,;:!?").split())
    anchor_key = " ".join(anchor.text.casefold().strip(" .,;:!?").split())
    generic = {
        "đau": {"đau"},
        "medication": {"kê", "dùng", "uống", "tiêm", "bôi", "ngừng", "tiếp tục"},
        "investigation": {"xét nghiệm", "chụp", "siêu âm", "mri", "x-quang"},
        "followup": {"tái khám", "gặp lại", "theo dõi", "giới thiệu"},
    }.get(anchor.kind, set())
    if quote_key in generic and anchor_key != quote_key:
        return False
    return _same_source_text(anchor.text, quote)


def _mark_clause_coverage(
    ledger: list[CoverageObligation],
    turns: Sequence[CandidateTurnExtraction],
) -> None:
    merged = {turn.turn_index: turn for turn in _merge_batch_turns(turns)}
    recognized_scopes = {
        (item.turn_index, item.scope_index)
        for item in ledger
        if _model_recognized_clause(item, merged.get(item.turn_index))
    }
    visible_count_by_turn: dict[int, int] = {}
    for item in ledger:
        if item.status != "non_obligation":
            visible_count_by_turn[item.turn_index] = visible_count_by_turn.get(item.turn_index, 0) + 1
    for clause in ledger:
        if clause.status == "non_obligation":
            continue
        current = merged.get(clause.turn_index)
        if not clause.mandatory:
            recognized = (
                _model_recognized_clause(clause, current)
                or (clause.turn_index, clause.scope_index) in recognized_scopes
                or (
                    bool(current and (current.events or current.unresolved_quotes))
                    and visible_count_by_turn.get(clause.turn_index) == 1
                )
            )
            clause.mandatory = recognized
            if not recognized:
                # A visible assertion remains eligible for the single sparse
                # recovery request. It only becomes code-owned no_fact after
                # both passes; it is never irreversibly filtered while its
                # initial provider task is still running.
                clause.status = "non_obligation" if clause.initial_complete else "recovery_pending"
                clause.uncovered_anchors = () if clause.initial_complete else clause.anchors
                continue
        anchors = _coverage_anchor_quotes(clause)
        uncovered = tuple(anchor for anchor in anchors if not _anchor_is_covered(clause, anchor, current))
        if not uncovered:
            clause.status = "covered"
            clause.uncovered_anchors = ()
        else:
            clause.uncovered_anchors = uncovered
            clause.status = "recovery_pending"


def _coverage_anchor_quotes(clause: CoverageObligation) -> tuple[_SourceAnchor, ...]:
    return clause.anchors or (_SourceAnchor(clause.start, clause.end, clause.text, "visibility"),)


def _anchor_is_covered(
    clause: CoverageObligation,
    anchor: str,
    current: CandidateTurnExtraction | None,
) -> bool:
    if current is None:
        return False
    if any(_quote_covers_anchor(anchor, quote) for quote in current.unresolved_quotes):
        return True
    return any(_candidate_covers_anchor(clause, anchor, event) for event in current.events)


def _candidate_covers_anchor(clause: CoverageObligation, anchor: _SourceAnchor, event) -> bool:
    direct_quotes = [event.concept_quote, event.evidence_quote]
    direct_quotes.extend(qualifier.quote for qualifier in event.qualifiers)
    if not any(_quote_covers_anchor(anchor, quote) for quote in direct_quotes):
        anchor_head = _anchor_head_for_quote(clause, anchor)
        expected_event_type = {
            "followup": "care_action",
            "investigation": "investigation",
            "medication": "medication",
        }.get(anchor_head)
        compatible_claim_anchors = [
            name for _, _, name in _clinical_anchor_matches(event.claim_quote) if name == anchor_head
        ]
        if not (
            expected_event_type == event.event_type
            and len(compatible_claim_anchors) == 1
            and _quote_covers_anchor(anchor, event.claim_quote)
        ):
            return False
    cue = _anchor_scope_cue(clause, anchor)
    return _coverage_semantics_match(
        cue,
        event_type=event.event_type,
        polarity=event.polarity,
        temporal_status=event.temporal_status,
    )


def _model_recognized_clause(
    clause: CoverageObligation,
    current: CandidateTurnExtraction | None,
) -> bool:
    if current is None:
        return False
    clause_key = clause.text.casefold()
    quotes = [
        quote
        for event in current.events
        for quote in (event.concept_quote, event.evidence_quote, event.claim_quote)
        if quote
    ]
    quotes.extend(current.unresolved_quotes)
    return any(
        quote.casefold() in clause_key or clause_key in quote.casefold() or _same_source_text(clause.text, quote)
        for quote in quotes
    )


def _anchor_scope_cue(clause: CoverageObligation, anchor: _SourceAnchor) -> str | None:
    """Resolve cue scope for one exact anchor instead of the whole sentence."""

    local_start = anchor.start - clause.start
    if local_start < 0 or local_start > len(clause.text):
        return clause.cue
    prefix = clause.text[:local_start]
    local = re.split(rf"{NOT_DECIMAL_SEPARATOR}(?:[.!?;\n]|\b(?:nhưng|tuy nhiên|còn)\b)", prefix, flags=re.I)[-1]
    comma_cuts = list(re.finditer(rf"{NOT_DECIMAL_SEPARATOR},", local))
    comma_local = local[comma_cuts[-1].end() :] if comma_cuts else local
    anchor_head = anchor.kind
    anchor_local_end = max(local_start, anchor.end - clause.start)
    action_scope = comma_local + clause.text[local_start:anchor_local_end]
    has_negation = re.search(
        r"\b(?:không|chưa|chẳng|phủ nhận|âm tính)\b",
        local,
        re.I,
    )
    if has_negation and not (
        bool(comma_cuts)
        and re.search(r"\b(?:không|chưa|chẳng|phủ nhận|âm tính)\b", comma_local, re.I) is None
        and anchor_head in {"medication", "investigation", "followup"}
    ):
        return "negation"
    if re.search(
        r"\b(?:sẽ|muốn|cần|kê|chỉ định|khuyên|khuyến nghị|"
        r"tái khám|theo dõi|giới thiệu|tiếp tục|ngừng)\b",
        action_scope,
        re.I,
    ):
        return "plan"
    if clause.cue == "assessment" and re.search(
        r"\b(?:chẩn đoán|đánh giá|kết luận|nghĩ là|nghi)\b",
        comma_local,
        re.I,
    ):
        return "assessment"
    if clause.cue == "history" and re.search(
        r"\b(?:trước đây|tiền sử|đã từng|cách đây|hồi đó)\b",
        local,
        re.I,
    ):
        return "history"
    return "numeric" if anchor.kind == "numeric" else None


def _anchor_head_for_quote(clause: CoverageObligation, anchor: _SourceAnchor) -> str | None:
    del clause
    return anchor.kind


def _audit_grounded_obligations(
    result: ClinicalEventsOutput,
    ledger: Sequence[CoverageObligation],
    raw_transcript: str,
    normalization: TranscriptNormalizationResult,
) -> ClinicalEventsOutput:
    """Do not let a provisionally covered candidate survive a grounding rejection silently."""

    issues = list(result.issues)
    unresolved = list(result.unresolved_spans)
    unresolved_keys = {(item.turn_index, item.source_span.start, item.source_span.end) for item in unresolved}
    unresolved_turns: set[int] = set()
    source_id = "src_" + hashlib.sha256(raw_transcript.encode("utf-8")).hexdigest()[:16]
    for clause in ledger:
        if not clause.mandatory or clause.status != "covered":
            continue
        missing = [
            anchor
            for anchor in _coverage_anchor_quotes(clause)
            if not any(_grounded_event_covers_anchor(clause, anchor, event) for event in result.events)
        ]
        if not missing:
            continue
        clause.status = "unresolved"
        unresolved_turns.add(clause.turn_index)
        issues.append(
            EventExtractionIssue(
                turn_index=clause.turn_index,
                raw_quote=clause.text,
                issue_type="uncovered_clinical_clause",
                severity="critical",
                message=(
                    "Clinical obligation was provisionally covered but its candidate did not survive "
                    "exact grounding: " + ", ".join(anchor.text for anchor in missing)
                ),
            )
        )
        turn = normalization.turns[clause.turn_index]
        raw_start, raw_end = normalization.map_span_to_original(
            turn.normalized_start + clause.start,
            turn.normalized_start + clause.end,
        )
        key = (clause.turn_index, raw_start, raw_end)
        if key not in unresolved_keys and raw_start < raw_end:
            unresolved_keys.add(key)
            unresolved.append(
                UnresolvedClinicalSpan(
                    source_id=source_id,
                    turn_index=clause.turn_index,
                    quote=raw_transcript[raw_start:raw_end],
                    source_span=SourceSpan(start=raw_start, end=raw_end),
                    reason="candidate_not_grounded",
                )
            )
    if not unresolved_turns:
        return result
    decisions = [
        ClinicalTurnDecision(
            turn_index=decision.turn_index,
            decision="unresolved" if decision.turn_index in unresolved_turns else decision.decision,
        )
        for decision in result.turn_decisions
    ]
    return result.model_copy(
        update={
            "issues": issues,
            "unresolved_spans": sorted(unresolved, key=lambda item: (item.turn_index, item.source_span.start)),
            "turn_decisions": decisions,
            "status": "degraded",
        }
    )


def _grounded_event_covers_anchor(clause: CoverageObligation, anchor: _SourceAnchor, event) -> bool:
    matching_evidence = [evidence for evidence in event.evidence if evidence.turn_index == clause.turn_index]
    if not matching_evidence:
        return False
    quotes = [event.concept]
    quotes.extend(evidence.mention_quote for evidence in matching_evidence)
    quotes.extend(evidence.context_quote for evidence in matching_evidence)
    quotes.extend(item.raw_value for item in event.qualifiers)
    if not any(_quote_covers_anchor(anchor, quote) for quote in quotes):
        return False
    cue = _anchor_scope_cue(clause, anchor)
    return _coverage_semantics_match(
        cue,
        event_type=event.event_type,
        polarity=event.polarity,
        temporal_status=event.temporal_status,
    )


def _coverage_semantics_match(
    cue: str | None,
    *,
    event_type: str,
    polarity: str,
    temporal_status: str,
) -> bool:
    """One semantic matcher shared by provisional and grounded coverage."""

    if cue == "negation":
        return polarity == "negated"
    if cue == "assessment":
        return event_type == "condition"
    if cue == "plan":
        return event_type in {"medication", "investigation", "care_action"} and temporal_status == "planned"
    if cue == "history":
        return event_type == "history" or temporal_status in {"historical", "resolved"}
    return True


def _recovery_priority(cue: str | None) -> int:
    return {
        "negation": 0,
        "numeric": 0,
        "assessment": 1,
        "plan": 1,
        "history": 2,
        "clinical_clause": 3,
        "short_answer": 4,
    }.get(cue, 9)


def _recovery_windows_for_clause(clause: CoverageObligation) -> tuple[TargetSlice, ...]:
    """Build exact, bounded source windows for uncovered atomic anchors."""

    anchors = clause.uncovered_anchors or _coverage_anchor_quotes(clause)
    windows: list[TargetSlice] = []
    for anchor in anchors:
        anchor_start = anchor.start - clause.start
        anchor_end = anchor.end - clause.start
        if anchor_start < 0 or anchor_end > len(clause.text) or anchor_end <= anchor_start:
            continue
        left_candidates = [
            item.end()
            for item in re.finditer(
                rf"{NOT_DECIMAL_SEPARATOR}(?:[,;]|\b(?:nhưng|tuy nhiên|còn)\b)",
                clause.text[:anchor_start],
                re.I,
            )
        ]
        left = left_candidates[-1] if left_candidates else 0
        following = re.search(
            rf"{NOT_DECIMAL_SEPARATOR}(?:[,;]|\b(?:nhưng|tuy nhiên|còn)\b)",
            clause.text[anchor_end:],
            re.I,
        )
        right = anchor_end + following.start() if following else len(clause.text)

        # Keep an explicit shared cue in the same exact context window. This
        # may include a preceding coordinated object, but the provider still
        # returns atomic evidence for the requested anchor.
        cue = _anchor_scope_cue(clause, anchor)
        prefix = clause.text[:anchor_start]
        cue_pattern = {
            "negation": r"\b(?:không|chưa|chẳng|phủ nhận|âm tính)\b",
            "plan": r"\b(?:sẽ|muốn|cần|kê|chỉ định|khuyên|khuyến nghị)\b",
            "history": r"\b(?:trước đây|tiền sử|đã từng|cách đây|hồi đó)\b",
        }.get(cue)
        if cue_pattern and re.search(cue_pattern, clause.text[left:anchor_start], re.I) is None:
            cue_matches = list(re.finditer(cue_pattern, prefix, re.I))
            if cue_matches:
                candidate = cue_matches[-1]
                between = prefix[candidate.end() :]
                if not re.search(rf"{NOT_DECIMAL_SEPARATOR}(?:[.!?;\n]|\b(?:nhưng|tuy nhiên|còn)\b)", between, re.I):
                    left = candidate.start()
        raw_window = clause.text[left:right]
        leading = len(raw_window) - len(raw_window.lstrip(" ,;:"))
        window_text = raw_window.strip(" ,;:")
        if window_text:
            window_start = clause.start + left + leading
            windows.append(
                TargetSlice(
                    source_turn_index=clause.turn_index,
                    start=window_start,
                    end=window_start + len(window_text),
                    text=window_text,
                )
            )
    if not windows:
        windows.append(TargetSlice(clause.turn_index, clause.start, clause.end, clause.text))
    return tuple(dict.fromkeys(windows))


_ATOMIC_HEAD_PATTERNS = (
    ("buồn nôn", re.compile(r"\bbuồn nôn\b", re.I)),
    ("khó thở", re.compile(r"\b(?:khó thở|hụt hơi)\b", re.I)),
    ("vết thương", re.compile(r"\b(?:vết thương|vết loét|vết phồng rộp)\b", re.I)),
    ("hoại tử", re.compile(r"\b(?:hoại tử|mô hoại tử)\b", re.I)),
    ("đau", re.compile(r"\bđau\b", re.I)),
    ("sưng", re.compile(r"\bsưng\b", re.I)),
    ("nôn", re.compile(r"\bnôn\b", re.I)),
    ("ho", re.compile(r"\bho\b", re.I)),
    ("sốt", re.compile(r"\bsốt\b", re.I)),
    ("huyết áp", re.compile(r"\bhuyết áp\b", re.I)),
    ("mạch", re.compile(r"\b(?:nhịp tim|(?<!tim )mạch(?!\s+máu))\b", re.I)),
    ("nhiệt độ", re.compile(r"\bnhiệt độ\b", re.I)),
    ("đường huyết", re.compile(r"\b(?:đường huyết|a1c|hgb a1c)\b", re.I)),
    ("phát ban", re.compile(r"\b(?:phát ban|dị ứng)\b", re.I)),
    ("viêm", re.compile(r"\b(?:viêm(?:\s+mô\s+tế\s+bào)?|nhiễm(?:\s+trùng)?)\b", re.I)),
    ("dịch", re.compile(r"\b(?:tích tụ dịch|tiết dịch|chảy máu)\b", re.I)),
    ("lộ xương", re.compile(r"\b(?:lộ xương|hoại tử|mùi)\b", re.I)),
    ("đỏ", re.compile(r"\bđỏ xung quanh\b", re.I)),
    ("nhịp thở", re.compile(r"\bnhịp thở\b", re.I)),
    ("bão hòa", re.compile(r"\b(?:độ bão hòa|bão hòa oxy)\b", re.I)),
    ("investigation", re.compile(r"\b(?:xét nghiệm|chụp|siêu âm|mri|x-quang)\b", re.I)),
    ("medication", re.compile(r"\b(?:kê|dùng|uống|tiêm|bôi|ngừng|tiếp tục)\b", re.I)),
    ("followup", re.compile(r"\b(?:tái khám|gặp lại|theo dõi|giới thiệu)\b", re.I)),
)

_COORDINATOR_RE = re.compile(
    rf"{NOT_DECIMAL_SEPARATOR}\s*(?:[,;]|\b(?:nhưng|tuy nhiên|và|với|kèm|còn|hay|hoặc)\b)\s*",
    re.I,
)
_PAIN_CHARACTER_ONLY_RE = re.compile(
    r"^(?:nhói|đâm|âm ỉ|sắc|buốt|quặn|rát|tức|nặng|dữ dội|thoáng qua|liên tục)\b",
    re.I,
)
_PAIN_SITE_RE = re.compile(
    r"\b(?:đầu|họng|ngực|bụng|thượng vị|lưng|cổ|vai|hông|đùi|gối|đầu gối|"
    r"chân|tay|mắt|tai|răng|hàm)\b",
    re.I,
)


def _clinical_anchor_matches(text: str) -> list[tuple[int, int, str]]:
    """Return non-overlapping clinical anchors, preferring the longest exact match."""

    matches = [
        (match.start(), match.end(), name)
        for name, pattern in _ATOMIC_HEAD_PATTERNS
        for match in pattern.finditer(text)
    ]
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))
    selected: list[tuple[int, int, str]] = []
    for candidate in matches:
        if any(candidate[0] < end and candidate[1] > start for start, end, _ in selected):
            continue
        selected.append(candidate)
    return sorted(selected)


def _expanded_anchor_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand a predicate through its coordinated object, not into the next fact."""

    following = _COORDINATOR_RE.search(text, end)
    member_end = following.start() if following else len(text)
    while member_end > end and text[member_end - 1] in " \t\r\n.,;:":
        member_end -= 1
    return start, max(end, member_end)


def _anchor_identity(kind: str, text: str) -> str:
    folded = " ".join(text.casefold().split()).strip(" ,;:")
    if kind == "đau":
        tail = re.sub(r"^đau\b", "", folded, count=1).strip()
        if tail and _PAIN_CHARACTER_ONLY_RE.match(tail) and _PAIN_SITE_RE.search(tail) is None:
            return "đau:character-list"
    if kind in {"medication", "investigation", "followup", "đau"}:
        return f"{kind}:{folded}"
    return f"{kind}:{folded}"


def _anchor_identity_from_match(text: str, start: int, end: int, kind: str) -> str:
    member_start, member_end = _expanded_anchor_span(text, start, end)
    return _anchor_identity(kind, text[member_start:member_end])


def _source_anchors(
    text: str,
    *,
    base_start: int,
    cue: str | None,
) -> tuple[_SourceAnchor, ...]:
    """Create distinct occurrence-owned anchors; never deduplicate by surface text."""

    anchors: list[_SourceAnchor] = []
    for start, end, kind in _clinical_anchor_matches(text):
        if kind == "vết thương" and re.search(
            r"\b(?:lành|chữa|che|băng)\s*$",
            text[max(0, start - 24) : start],
            re.I,
        ):
            continue
        mention_start, mention_end = _expanded_anchor_span(text, start, end)
        mention = text[mention_start:mention_end].strip(" ,;:")
        leading = len(text[mention_start:mention_end]) - len(text[mention_start:mention_end].lstrip(" ,;:"))
        anchors.append(
            _SourceAnchor(
                start=base_start + mention_start + leading,
                end=base_start + mention_start + leading + len(mention),
                text=mention,
                kind=kind,
            )
        )
    numeric_pattern = re.compile(
        r"\b\d+(?:[.,/]\d+)*\s*(?:mg|mcg|g|ml|mmhg|mg/dl|mmol/l|%|°c|"
        r"lần|ngày|tuần|tháng|năm)\b",
        re.I,
    )
    if cue == "numeric" or numeric_pattern.search(text):
        anchors.extend(
            _SourceAnchor(
                start=base_start + match.start(),
                end=base_start + match.end(),
                text=match.group(0),
                kind="numeric",
            )
            for match in numeric_pattern.finditer(text)
        )
    if not anchors:
        anchors.append(
            _SourceAnchor(
                start=base_start,
                end=base_start + len(text),
                text=text,
                kind="visibility",
            )
        )
    return tuple(sorted(anchors, key=lambda item: (item.start, item.end, item.kind)))


def _clinical_atom_spans(text: str) -> list[tuple[int, int, str]]:
    """Split independent objects without dropping a shared negation cue."""

    atoms: list[tuple[int, int, str]] = []
    for coarse_start, coarse_end, coarse_text in _clause_spans(text):
        segments = _negation_scope_segments(coarse_start, coarse_end, coarse_text)
        for segment_start, segment_end, segment_text in segments:
            anchors = _clinical_anchor_matches(segment_text)
            distinct_identities = {
                _anchor_identity_from_match(segment_text, start, end, name) for start, end, name in anchors
            }
            # A coordinated negative list keeps one exact span so every object
            # remains inside the explicit negation scope given to the model.
            if len(distinct_identities) < 2 or _negation_count(segment_text):
                atoms.append((segment_start, segment_end, segment_text))
                continue
            left_ends: list[int] = []
            right_starts: list[int] = []
            for left, right in zip(anchors, anchors[1:], strict=False):
                between = segment_text[left[1] : right[0]]
                separators = list(
                    re.finditer(
                        rf"{NOT_DECIMAL_SEPARATOR}(?:[,;]|\b(?:nhưng|và|với|kèm|còn|hay)\b)\s*",
                        between,
                        re.I,
                    )
                )
                if separators:
                    separator = separators[-1]
                    left_ends.append(segment_start + left[1] + separator.start())
                    right_starts.append(segment_start + left[1] + separator.end())
            starts = [segment_start, *right_starts]
            ends = [*left_ends, segment_end]
            for start, end in zip(starts, ends, strict=True):
                raw = text[start:end]
                left_trim = len(raw) - len(raw.lstrip())
                right_trim = len(raw.rstrip())
                if right_trim > left_trim:
                    atoms.append((start + left_trim, start + right_trim, raw[left_trim:right_trim]))
    return atoms or [(0, len(text), text)]


def _negation_scope_segments(
    coarse_start: int,
    coarse_end: int,
    coarse_text: str,
) -> list[tuple[int, int, str]]:
    """Adversatives end a negation scope; plain coordination does not."""

    if not _negation_count(coarse_text):
        return [(coarse_start, coarse_end, coarse_text)]
    cuts = [(match.start(), match.end()) for match in re.finditer(r"\b(?:nhưng|tuy nhiên|còn)\b", coarse_text, re.I)]
    cuts.extend(
        (match.start(), match.end())
        for match in re.finditer(rf"{NOT_DECIMAL_SEPARATOR},\s*(?=[^,;.!?]*\d)", coarse_text)
    )
    cuts.sort()
    if not cuts:
        return [(coarse_start, coarse_end, coarse_text)]
    segments: list[tuple[int, int, str]] = []
    cursor = 0
    for cut_start, cut_end in [*cuts, (len(coarse_text), len(coarse_text))]:
        left, right = cursor, cut_start
        raw = coarse_text[left:right]
        left_trim = len(raw) - len(raw.lstrip(" ,"))
        right_trim = len(raw.rstrip())
        if right_trim > left_trim:
            start = coarse_start + left + left_trim
            end = coarse_start + left + right_trim
            segments.append((start, end, coarse_text[left + left_trim : left + right_trim]))
        cursor = cut_end
    return segments or [(coarse_start, coarse_end, coarse_text)]


def _is_clinical_short_answer(
    normalization: TranscriptNormalizationResult,
    turn_index: int,
) -> bool:
    turn = normalization.turns[turn_index]
    compact = turn.text.strip()
    if turn.speaker != "patient" or len(compact) > 120 or len(compact.split()) > 16:
        return False
    if turn_index == 0:
        return False
    question = normalization.turns[turn_index - 1]
    return question.speaker == "doctor" and _is_pure_question(question.text.strip())


def _code_owned_short_answer_turn(
    normalization: TranscriptNormalizationResult,
    turn_index: int,
) -> CandidateTurnExtraction | None:
    """Materialize a bounded patient answer when a clinical question grounds it."""

    if not _is_clinical_short_answer(normalization, turn_index):
        return None
    answer = normalization.turns[turn_index].text.strip().strip(" \t\r\n.,;:!?")
    if CODE_OWNED_SHORT_ANSWER_RE.fullmatch(answer) is None:
        return None

    question_index = turn_index - 1
    question = normalization.turns[question_index].text.strip()
    clinical_question = bool(CLINICAL_CUE_RE.search(question) or SHORT_ANSWER_CLINICAL_CONTEXT_RE.search(question))
    if not clinical_question and SHORT_ANSWER_MEASUREMENT_QUESTION_RE.search(question):
        clinical_question = any(
            CLINICAL_CUE_RE.search(normalization.turns[index].text)
            or SHORT_ANSWER_CLINICAL_CONTEXT_RE.search(normalization.turns[index].text)
            for index in range(max(0, question_index - 3), question_index)
        )
    if not clinical_question:
        return None

    context = question
    if SHORT_ANSWER_MEASUREMENT_QUESTION_RE.search(question):
        for index in range(question_index - 1, max(-1, question_index - 4), -1):
            candidate_context = normalization.turns[index].text
            if CLINICAL_CUE_RE.search(candidate_context) or SHORT_ANSWER_CLINICAL_CONTEXT_RE.search(candidate_context):
                context = candidate_context
                break
    folded = context.casefold()
    if "dị ứng" in folded:
        event_type = "allergy"
    elif re.search(r"\b(?:thuốc|liều|uống|dùng|tiêm|bôi|hít)\b", folded):
        event_type = "medication"
    elif re.search(r"\b(?:tiền sử|đã từng|từng bị|phẫu thuật|hút thuốc|rượu|bia)\b", folded):
        event_type = "history"
    elif re.search(r"\b(?:huyết áp|đường huyết|nhiệt độ|xét nghiệm|chụp)\b", folded):
        event_type = "observation"
    else:
        event_type = "symptom"

    polarity = "negated" if answer.casefold() in {"không", "chưa", "no", "not yet"} else "affirmed"
    temporal_status = "historical" if event_type == "history" else "active"
    event = CandidateClinicalEvent(
        concept_quote=answer,
        evidence_quote=answer,
        claim_quote=answer,
        event_type=event_type,
        polarity=polarity,
        temporal_status=temporal_status,
        verification_status=None,
        qualifiers=_extract_candidate_qualifiers(event_type, answer),
        antecedent=None,
    )
    return CandidateTurnExtraction(turn_index=turn_index, events=[event])


def _is_exam_scaffolding(text: str) -> bool:
    """Recognize a pure exam action without treating a reported finding as scaffolding."""

    compact = " ".join(text.strip().split()).strip(" \t\r\n.,;:!?")
    return bool(compact and EXAM_SCAFFOLD_RE.fullmatch(compact))


def _atomic_head(text: str) -> str | None:
    return next((name for name, pattern in _ATOMIC_HEAD_PATTERNS if pattern.search(text)), None)


def _atomic_identity(text: str) -> str | None:
    match = next(
        ((start, end, name) for start, end, name in _clinical_anchor_matches(text)),
        None,
    )
    if match is None:
        return None
    return _anchor_identity_from_match(text, *match)


def _composite_evidence_fragments(event_type: str, evidence_quote: str) -> list[str]:
    fragments = [
        fragment.strip(" ,;:")
        for fragment in re.split(
            r"\s*;\s*|,\s*(?:nhưng|và|còn|kèm)\s+|\s+(?:nhưng|kèm|và)\s+",
            evidence_quote,
            flags=re.IGNORECASE,
        )
        if fragment.strip(" ,;:")
    ]
    if len(fragments) < 2:
        return [evidence_quote]
    heads = [_atomic_head(fragment) for fragment in fragments]
    identities = [_atomic_identity(fragment) for fragment in fragments]
    independent = [
        (fragment, head, identity)
        for fragment, head, identity in zip(fragments, heads, identities, strict=True)
        if head and identity
    ]
    if len(independent) < 2:
        return [evidence_quote]
    independent_identities = {identity for _, _, identity in independent}
    negation_scopes = {bool(NEGATION_RE.search(fragment)) for fragment, _, _ in independent}
    temporal_scopes = {
        "planned"
        if re.search(r"\b(?:sẽ|dự kiến|kế hoạch|chỉ định)\b", fragment, re.I)
        else "past"
        if re.search(r"\b(?:đã|trước đây|đã từng)\b", fragment, re.I)
        else "current"
        for fragment, _, _ in independent
    }
    action_event = event_type in {"medication", "investigation", "care_action"}
    if len(independent_identities) > 1 or len(negation_scopes) > 1 or len(temporal_scopes) > 1:
        return [fragment for fragment, _, _ in independent]
    if (
        action_event
        and len(
            {PLAN_RE.search(fragment).group(0).casefold() for fragment, _, _ in independent if PLAN_RE.search(fragment)}
        )
        > 1
    ):
        return [fragment for fragment, _, _ in independent]
    return [evidence_quote]


def _is_pure_question(text: str) -> bool:
    if not text.strip().endswith("?"):
        return False
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    if any(not sentence.endswith("?") for sentence in sentences):
        return False
    # A clinician assertion followed by a confirmation tag remains a target.
    if re.search(
        r"\b(?:tôi|chúng ta|bác sĩ)\s+(?:sẽ\s+)?(?:kê|chỉ định|cho|đề nghị|khuyên|"
        r"đánh giá|nghĩ|dự kiến)\b|\b(?:kế hoạch|đánh giá|chẩn đoán)\s+(?:là|hiện tại)\b",
        text,
        re.IGNORECASE,
    ):
        return False
    return True
