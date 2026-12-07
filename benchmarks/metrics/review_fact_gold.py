"""Build a conservative transcript-reviewed clinical fact-gold release set.

The legacy fact gold was derived from reference SOAP notes.  It remains useful
as a diagnostic corpus, but a SOAP statement is not sufficient evidence for a
release gate.  This module keeps only clinical facts that can be deterministically
grounded in an assertion in the source transcript.  Ambiguous facts are written
to a review queue instead of being labelled ``transcript_supported``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.extraction.concepts import canonicalize_concept

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE_GOLD = REPOSITORY_ROOT / "benchmarks" / "SOAP-Benchmark-VN" / "fact-gold-vi"
DEFAULT_TRANSCRIPTS = REPOSITORY_ROOT / "benchmarks" / "SOAP-Benchmark-VN" / "aci-benchmark-vi"
DEFAULT_OUTPUT = REPOSITORY_ROOT / "benchmarks" / "SOAP-Benchmark-VN" / "fact-gold-vi-transcript"

CLINICAL_EVENT_TYPES = {
    "symptom",
    "condition",
    "observation",
    "medication",
    "allergy",
    "investigation",
    "care_action",
    "history",
}
STOP_WORDS = {
    "bệnh",
    "bệnh nhân",
    "người bệnh",
    "của",
    "bạn",
    "anh",
    "chị",
    "tôi",
    "có",
    "được",
    "đã",
    "đang",
    "sẽ",
    "một",
    "các",
    "và",
    "hoặc",
    "là",
    "về",
    "ở",
    "trên",
    "dưới",
    "trong",
    "với",
    "cho",
    "từ",
    "đến",
    "này",
    "đó",
    "bất",
    "kỳ",
}
NON_CLINICAL_RE = re.compile(
    r"\b(?:đồng ý (?:với )?(?:kế hoạch|điều trị)|hiểu (?:và )?đồng ý|"
    r"mua (?:một )?(?:đôi )?giày|loại giày|thích (?:đôi )?giày|đi du lịch|"
    r"nghề nghiệp|công việc|sở thích|nam giới|nữ giới|tuổi)\b",
    re.IGNORECASE,
)
NON_FINDING_OBSERVATION_RE = re.compile(
    r"^(?:nghe|kiểm tra|khám|đánh giá|thực hiện)\b",
    re.IGNORECASE,
)
INVESTIGATION_CONCEPT_RE = re.compile(
    r"\b(?:x-?quang|ct|mri|siêu âm|xét nghiệm|điện tâm đồ|ekg|"
    r"nội soi|sinh thiết|chụp|đo chỉ số)\b",
    re.IGNORECASE,
)
COMPOSITE_CONCEPT_RE = re.compile(r"[,;]|\b(?:và|hoặc)\b", re.IGNORECASE)
CLINICAL_HISTORY_RE = re.compile(
    r"\b(?:tiền sử|chẩn đoán|phẫu thuật|mổ|nhập viện|xuất viện|chấn thương|"
    r"thai|sinh|kinh nguyệt|hút thuốc|thuốc lá|rượu|bia|ma túy|gia đình|"
    r"ung thư|đái tháo đường|tiểu đường|tăng huyết áp|hen|viêm|nhiễm|"
    r"đau|sốt|dị ứng|bệnh|hội chứng|đột quỵ|nhồi máu|gãy|co giật|"
    r"điều trị|thuốc|xạ trị|hóa trị|vắc ?xin|tiêm chủng)\b",
    re.IGNORECASE,
)
NEGATION_RE = re.compile(
    r"\b(?:không|chưa|chẳng|phủ nhận|không còn|không bị|không có)\b",
    re.IGNORECASE,
)
UNCERTAINTY_RE = re.compile(
    r"\b(?:có thể|có lẽ|nghi ngờ|khả năng|không chắc|dường như|cân nhắc)\b",
    re.IGNORECASE,
)
QUESTION_RE = re.compile(
    r"\?|\b(?:phải không|đúng không|hay không|bao lâu|như thế nào|"
    r"bạn có|anh có|chị có)\b",
    re.IGNORECASE,
)
AFFIRMATIVE_SHORT_RE = re.compile(r"^(?:vâng|có|đúng|được|ừ|ừm)(?:\b|[,.!])", re.IGNORECASE)
NEGATIVE_SHORT_RE = re.compile(r"^(?:không|chưa|không có)(?:\b|[,.!])", re.IGNORECASE)
PLAN_RE = re.compile(
    r"\b(?:sẽ|muốn|khuyến nghị|đề nghị|chỉ định|kê đơn|kế hoạch|"
    r"theo dõi|tái khám|tiếp tục|bắt đầu|ngừng)\b",
    re.IGNORECASE,
)
ASSESSMENT_RE = re.compile(
    r"\b(?:đánh giá|chẩn đoán|nghĩ rằng|nghi ngờ|phù hợp với|do)\b",
    re.IGNORECASE,
)
LEADING_NEGATION_RE = re.compile(
    r"^(?:(?:bệnh nhân|người bệnh|tôi|anh|chị)\s+)?"
    r"(?:phủ nhận(?:\s+(?:bất kỳ|việc))?|không(?:\s+có|\s+bị)?|chưa)\s+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TranscriptTurn:
    index: int
    role: str
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class GroundedSupport:
    method: str
    quote: str
    start: int
    end: int
    role: str
    turn_indices: tuple[int, ...]
    spans: tuple[tuple[int, str, int, int], ...]


def _canonical(value: str) -> str:
    normalized = unicodedata.normalize("NFC", str(value or "")).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE).split())


def _tokens(value: str) -> list[str]:
    return [
        token for token in _canonical(value).split() if token not in STOP_WORDS and (len(token) > 1 or token.isdigit())
    ]


def _parse_turns(transcript: str) -> list[TranscriptTurn]:
    markers = list(re.finditer(r"^\[(doctor|patient)\]\s*", transcript, re.MULTILINE | re.IGNORECASE))
    turns: list[TranscriptTurn] = []
    for index, marker in enumerate(markers):
        raw_start = marker.end()
        raw_end = markers[index + 1].start() if index + 1 < len(markers) else len(transcript)
        raw = transcript[raw_start:raw_end]
        left = len(raw) - len(raw.lstrip())
        text = raw.strip()
        if not text:
            continue
        start = raw_start + left
        turns.append(
            TranscriptTurn(
                index=len(turns),
                role=marker.group(1).casefold(),
                text=text,
                start=start,
                end=start + len(text),
            )
        )
    return turns


def _clinical_core(value: str, event_type: str) -> str:
    core = canonicalize_concept(value, event_type)
    core = LEADING_NEGATION_RE.sub("", core).strip()
    core = re.sub(r"^(?:bất kỳ|việc)\s+", "", core, flags=re.IGNORECASE)
    return core or canonicalize_concept(value, event_type)


def _is_clinical_fact(fact: Mapping[str, Any]) -> tuple[bool, str]:
    event_type = str(fact.get("event_type") or "")
    concept = str(fact.get("concept") or "")
    statement = str(fact.get("statement") or "")
    if event_type not in CLINICAL_EVENT_TYPES:
        return False, "non_clinical_event_type"
    if NON_CLINICAL_RE.search(f"{concept} {statement}"):
        return False, "non_clinical_content"
    if event_type == "observation" and NON_FINDING_OBSERVATION_RE.search(concept):
        return False, "non_finding_observation"
    if event_type in {"investigation", "care_action", "medication"} and COMPOSITE_CONCEPT_RE.search(concept):
        return False, "non_atomic_clinical_fact"
    if event_type == "observation" and re.search(r"\bhoặc\b", concept, re.IGNORECASE):
        return False, "non_atomic_clinical_fact"
    if event_type == "history" and not CLINICAL_HISTORY_RE.search(concept):
        return False, "non_clinical_history"
    return True, "clinical"


def _variant_values(fact: Mapping[str, Any]) -> list[str]:
    event_type = str(fact.get("event_type") or "")
    raw_values = [fact.get("concept"), *(fact.get("accepted_concepts") or [])]
    values: list[str] = []
    for raw in raw_values:
        if not raw:
            continue
        for value in (str(raw), _clinical_core(str(raw), event_type)):
            if _canonical(value) and _canonical(value) not in {_canonical(item) for item in values}:
                values.append(value)
    return values


def _turn_matches_variant(turn: TranscriptTurn, variant: str) -> bool:
    normalized_turn = _canonical(turn.text)
    normalized_variant = _canonical(variant)
    if not normalized_variant:
        return False
    if re.search(rf"(?<!\w){re.escape(normalized_variant)}(?!\w)", normalized_turn):
        return True
    wanted = _tokens(variant)
    available = Counter(_tokens(turn.text))
    if len(wanted) < 2:
        return bool(wanted and len(wanted[0]) >= 4 and available[wanted[0]] > 0)
    return not (Counter(wanted) - available)


def _matching_segments(turn: TranscriptTurn, variants: Sequence[str]) -> list[tuple[str, int, int]]:
    segments: list[tuple[str, int, int]] = []
    for match in re.finditer(r"[^.!?;\n]+(?:[.!?;]+|$)", turn.text):
        raw = match.group(0)
        left = len(raw) - len(raw.lstrip())
        text = raw.strip()
        if not text or not any(
            _turn_matches_variant(
                TranscriptTurn(turn.index, turn.role, text, turn.start, turn.end),
                variant,
            )
            for variant in variants
        ):
            continue
        start = turn.start + match.start() + left
        segments.append((text, start, start + len(text)))
    return segments


def _local_polarity_text(turn: TranscriptTurn, variants: Sequence[str]) -> str:
    words = _canonical(turn.text).split()
    positions: list[int] = []
    for variant in variants:
        wanted = _tokens(variant)
        if not wanted:
            continue
        for index, word in enumerate(words):
            if word == wanted[0]:
                positions.append(index)
    if not positions:
        return turn.text
    position = min(positions)
    return " ".join(words[max(0, position - 8) : position + 8])


def _polarity_supported(polarity: str, text: str) -> bool:
    negated = bool(NEGATION_RE.search(text))
    uncertain = bool(UNCERTAINTY_RE.search(text))
    if polarity == "negated":
        return negated
    if polarity == "uncertain":
        return uncertain
    if polarity == "affirmed":
        return not negated and not uncertain
    return False


def _find_support(fact: Mapping[str, Any], turns: Sequence[TranscriptTurn]) -> GroundedSupport | None:
    variants = _variant_values(fact)
    polarity = str(fact.get("polarity") or "unknown")
    candidates = [
        (turn, segment, start, end) for turn in turns for segment, start, end in _matching_segments(turn, variants)
    ]

    for turn, segment, start, end in candidates:
        # Speaker tags in the translated ACI corpus are occasionally swapped.
        # Assertion semantics and SOAP section are therefore stronger evidence
        # than the tag alone, while a question still cannot support a fact.
        if QUESTION_RE.search(segment):
            continue
        local_text = _local_polarity_text(
            TranscriptTurn(turn.index, turn.role, segment, start, end),
            variants,
        )
        if _polarity_supported(polarity, local_text):
            return GroundedSupport(
                method="direct_assertion_v1",
                quote=segment,
                start=start,
                end=end,
                role=turn.role,
                turn_indices=(turn.index,),
                spans=((turn.index, segment, start, end),),
            )

    # A clinician question plus a bounded patient answer is evidence for a
    # patient-reported fact.  The question alone is never sufficient.
    if fact.get("documentation_context") == "patient_report":
        by_index = {turn.index: turn for turn in turns}
        for question, segment, start, _ in candidates:
            if not QUESTION_RE.search(segment):
                continue
            answer = by_index.get(question.index + 1)
            if answer is None:
                continue
            answer_text = answer.text.strip()
            supported = (
                (polarity == "negated" and bool(NEGATIVE_SHORT_RE.search(answer_text)))
                or (polarity == "affirmed" and bool(AFFIRMATIVE_SHORT_RE.search(answer_text)))
                or (polarity == "uncertain" and bool(UNCERTAINTY_RE.search(answer_text)))
            )
            if supported:
                return GroundedSupport(
                    method="question_answer_v1",
                    quote=f"{segment}\n{answer.text}",
                    start=start,
                    end=answer.end,
                    role="patient",
                    turn_indices=(question.index, answer.index),
                    spans=(
                        (question.index, segment, start, start + len(segment)),
                        (answer.index, answer.text, answer.start, answer.end),
                    ),
                )
    return None


def _review_context(fact: Mapping[str, Any], support: GroundedSupport) -> str:
    section = str(fact.get("section") or "")
    if section == "plan":
        return "clinician_plan"
    if section == "assessment":
        return "clinician_assessment"
    if section == "objective":
        return "clinician_observation"
    if support.method == "question_answer_v1" or support.role == "patient":
        return "patient_report"
    if PLAN_RE.search(support.quote):
        return "clinician_plan"
    if ASSESSMENT_RE.search(support.quote):
        return "clinician_assessment"
    return str(fact.get("documentation_context") or "patient_report")


def _supported_qualifiers(fact: Mapping[str, Any], support: GroundedSupport) -> tuple[list[Any], list[Any]]:
    kept: list[Any] = []
    omitted: list[Any] = []
    normalized_quote = _canonical(support.quote)
    for qualifier in fact.get("qualifiers") or []:
        if not isinstance(qualifier, Mapping):
            omitted.append(qualifier)
            continue
        values = [qualifier.get(key) for key in ("value", "raw_value", "quote")]
        unit = qualifier.get("unit")
        if unit and qualifier.get("value") not in (None, ""):
            values.append(f"{qualifier['value']} {unit}")
        if any(
            _canonical(str(value)) and re.search(rf"(?<!\w){re.escape(_canonical(str(value)))}(?!\w)", normalized_quote)
            for value in values
            if value not in (None, "")
        ):
            kept.append(dict(qualifier))
        else:
            omitted.append(dict(qualifier))
    return kept, omitted


def _review_fact(fact: Mapping[str, Any], turns: Sequence[TranscriptTurn]) -> tuple[dict[str, Any] | None, str]:
    clinical, reason = _is_clinical_fact(fact)
    if not clinical:
        return None, reason
    support = _find_support(fact, turns)
    if support is None:
        return None, "no_unambiguous_transcript_assertion"

    reviewed = dict(fact)
    event_type = str(reviewed.get("event_type") or "")
    if event_type == "allergy" and re.search(r"\b(?:hút thuốc|thuốc lá)\b", str(reviewed.get("concept") or ""), re.I):
        event_type = "history"
        reviewed["event_type"] = event_type
    if event_type == "observation" and INVESTIGATION_CONCEPT_RE.search(str(reviewed.get("concept") or "")):
        event_type = "investigation"
        reviewed["event_type"] = event_type
    original_concept = str(reviewed.get("concept") or "")
    reviewed["concept"] = _clinical_core(original_concept, event_type)
    aliases = [str(value) for value in reviewed.get("accepted_concepts") or [] if str(value).strip()]
    if _canonical(original_concept) != _canonical(reviewed["concept"]):
        aliases.append(original_concept)
    reviewed["accepted_concepts"] = list(dict.fromkeys(aliases))
    reviewed["documentation_context"] = _review_context(reviewed, support)
    kept_qualifiers, omitted_qualifiers = _supported_qualifiers(reviewed, support)
    reviewed["qualifiers"] = kept_qualifiers
    reviewed["support"] = {
        "kind": "transcript_supported",
        "review_status": "auto_verified",
        "method": support.method,
        "transcript_quote": support.quote,
        "transcript_start": support.start,
        "transcript_end": support.end,
        "span_semantics": "exact" if len(support.spans) == 1 else "bounding_non_contiguous",
        "turn_indices": list(support.turn_indices),
        "transcript_spans": [
            {
                "turn_index": turn_index,
                "quote": quote,
                "start": start,
                "end": end,
            }
            for turn_index, quote, start, end in support.spans
        ],
        "omitted_soap_qualifier_count": len(omitted_qualifiers),
    }
    return reviewed, "transcript_supported"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_reviewed_gold(
    *,
    source_gold: Path = DEFAULT_SOURCE_GOLD,
    transcripts: Path = DEFAULT_TRANSCRIPTS,
    output: Path = DEFAULT_OUTPUT,
) -> dict[str, Any]:
    source_manifest_path = source_gold / "manifest.json"
    if not source_manifest_path.is_file():
        raise ValueError(f"Source fact-gold manifest does not exist: {source_manifest_path}")
    source_manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
    output.mkdir(parents=True, exist_ok=True)

    case_entries: list[dict[str, Any]] = []
    review_queue: list[dict[str, Any]] = []
    split_counts: Counter[str] = Counter()
    section_counts: Counter[str] = Counter()
    event_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    fact_count = 0

    for item in source_manifest.get("cases", []):
        source_path = source_gold / str(item["file"])
        transcript_path = transcripts / str(item["file"])
        if not source_path.is_file() or not transcript_path.is_file():
            raise ValueError(f"Missing source pair for {item.get('case_id')}")
        source_case = json.loads(source_path.read_text(encoding="utf-8"))
        transcript_case = json.loads(transcript_path.read_text(encoding="utf-8"))
        transcript_text = str((transcript_case.get("transcript") or {}).get("text") or "")
        turns = _parse_turns(transcript_text)
        reviewed_facts: list[dict[str, Any]] = []
        seen_signatures: set[tuple[str, str, str, str, str]] = set()
        for fact in source_case.get("facts") or []:
            reviewed, reason = _review_fact(fact, turns)
            if reviewed is not None:
                signature = (
                    str(reviewed.get("event_type") or ""),
                    _canonical(str(reviewed.get("concept") or "")),
                    str(reviewed.get("polarity") or ""),
                    str(reviewed.get("temporal_status") or ""),
                    str(reviewed.get("documentation_context") or ""),
                )
                if signature in seen_signatures:
                    reviewed = None
                    reason = "duplicate_release_fact"
                else:
                    seen_signatures.add(signature)
            reason_counts[reason] += 1
            if reviewed is None:
                review_queue.append(
                    {
                        "case_id": source_case["case_id"],
                        "fact_id": fact.get("fact_id"),
                        "reason": reason,
                        "event_type": fact.get("event_type"),
                        "concept": fact.get("concept"),
                        "polarity": fact.get("polarity"),
                        "statement": fact.get("statement"),
                    }
                )
                continue
            reviewed_facts.append(reviewed)
            section_counts[str(reviewed.get("section") or "unknown")] += 1
            event_counts[str(reviewed.get("event_type") or "unknown")] += 1

        reviewed_case = {
            **source_case,
            "schema_version": "1.1",
            "benchmark_id": "aci-bench-vi-fact-transcript-reviewed",
            "review": {
                "method": "deterministic_clinical_assertion_v1",
                "source_gold_sha256": _sha256(source_path),
                "transcript_source_sha256": _sha256(transcript_path),
                "source_fact_count": len(source_case.get("facts") or []),
                "supported_fact_count": len(reviewed_facts),
            },
            "facts": reviewed_facts,
        }
        destination = output / source_path.name
        destination.write_text(json.dumps(reviewed_case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        case_entries.append(
            {
                "case_id": source_case["case_id"],
                "file": destination.name,
                "sha256": _sha256(destination),
                "fact_count": len(reviewed_facts),
            }
        )
        fact_count += len(reviewed_facts)
        split_counts[str(source_case.get("split") or "unknown")] += 1

    queue_path = output / "review_queue.jsonl"
    queue_path.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in review_queue),
        encoding="utf-8",
    )
    manifest = {
        "schema_version": "1.1",
        "benchmark_id": "aci-bench-vi-fact-transcript-reviewed",
        "source_dataset": source_manifest.get("source_dataset", "ACI-BENCH"),
        "source_gold_directory": str(source_gold),
        "source_gold_manifest_sha256": _sha256(source_manifest_path),
        "transcript_directory": str(transcripts),
        "review_method": "deterministic_clinical_assertion_v1",
        "release_scope": "clinical facts with unambiguous transcript support only",
        "case_count": len(case_entries),
        "fact_count": fact_count,
        "transcript_supported_fact_count": fact_count,
        "review_queue_count": len(review_queue),
        "split_counts": dict(sorted(split_counts.items())),
        "section_fact_counts": dict(sorted(section_counts.items())),
        "event_type_counts": dict(sorted(event_counts.items())),
        "review_reason_counts": dict(sorted(reason_counts.items())),
        "review_queue_file": queue_path.name,
        "review_queue_sha256": _sha256(queue_path),
        "cases": case_entries,
    }
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-gold", type=Path, default=DEFAULT_SOURCE_GOLD)
    parser.add_argument("--transcripts", type=Path, default=DEFAULT_TRANSCRIPTS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        manifest = build_reviewed_gold(
            source_gold=args.source_gold,
            transcripts=args.transcripts,
            output=args.output,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False))
        return 2
    print(
        json.dumps(
            {
                "status": "ok",
                "output": str(args.output),
                "case_count": manifest["case_count"],
                "fact_count": manifest["fact_count"],
                "review_queue_count": manifest["review_queue_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
