"""Evaluate structured clinical events against the ACI-Bench VI fact gold.

Unlike the SOAP sentence-overlap proxy, this evaluator performs one-to-one
matching on exact canonical ``event_type + concept``.  A strict match also
requires every semantic attribute and qualifier to agree with gold.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.extraction.concepts import canonicalize_concept

CASE_ID_RE = re.compile(r"D2N\d+-aci", re.IGNORECASE)
SEMANTIC_ATTRIBUTES = (
    "polarity",
    "temporal_status",
    "documentation_context",
    "verification_status",
    "qualifiers",
)
CONCEPT_EXTERNAL_QUALIFIERS = {
    "duration",
    "onset",
    "severity",
    "acuity",
    "course",
    "value",
    "unit",
    "dose",
    "route",
    "frequency",
    "followup_interval",
}
RELEASE_THRESHOLDS = {
    "clinical_score": 0.80,
    "evidence_aligned_recall": 0.70,
    "polarity_accuracy": 0.80,
    "qualifier_requirement_coverage": 0.80,
}
EVIDENCE_CONCEPT_SIMILARITY_THRESHOLD = 0.35
RELEASE_CLINICAL_EVENT_TYPES = {
    "symptom",
    "condition",
    "observation",
    "medication",
    "allergy",
    "investigation",
    "care_action",
    "history",
}


def canonical(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE).split())


def _ratio(numerator: int, denominator: int, *, empty: float) -> float:
    return round(numerator / denominator, 6) if denominator else empty


def _overlap(matches: int, predicted: int, gold: int) -> dict[str, int | float]:
    precision = _ratio(matches, predicted, empty=1.0 if gold == 0 else 0.0)
    recall = _ratio(matches, gold, empty=1.0 if predicted == 0 else 0.0)
    return {
        "matched": matches,
        "predicted": predicted,
        "gold": gold,
        "precision": precision,
        "recall": recall,
        "f1": round(2 * precision * recall / (precision + recall), 6) if precision + recall else 0.0,
    }


def _case_id(payload: Mapping[str, Any], path: Path) -> str | None:
    for container in (payload, payload.get("state")):
        if not isinstance(container, Mapping):
            continue
        for key in ("case_id", "encounter_id", "workflow_run_id"):
            value = container.get(key)
            if isinstance(value, str) and CASE_ID_RE.fullmatch(value.strip()):
                return value.strip()
    match = CASE_ID_RE.search(path.stem)
    return match.group(0) if match else None


def _clinical_events(payload: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    containers: list[Any] = [payload]
    containers.extend(
        payload[key]
        for key in ("state", "output", "result", "response")
        if isinstance(payload.get(key), Mapping)
    )
    for container in containers:
        event_payload = container.get("clinical_events") if isinstance(container, Mapping) else None
        if isinstance(event_payload, Mapping) and isinstance(event_payload.get("events"), list):
            return [event for event in event_payload["events"] if isinstance(event, dict)]
        if isinstance(event_payload, list):
            return [event for event in event_payload if isinstance(event, dict)]
        if isinstance(container, Mapping) and isinstance(container.get("events"), list):
            return [event for event in container["events"] if isinstance(event, dict)]
    return None


def load_predictions(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    source = Path(path)
    if not source.exists():
        raise ValueError(f"Prediction input does not exist: {source}")
    files = [source] if source.is_file() else sorted((*source.rglob("*.json"), *source.rglob("*.jsonl")))
    records: dict[str, list[dict[str, Any]]] = {}
    for file_path in files:
        if file_path.name in {"manifest.json", "metrics.json", "performance.json", "run_summary.json"}:
            continue
        payloads = (
            [json.loads(line) for line in file_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if file_path.suffix.casefold() == ".jsonl"
            else [json.loads(file_path.read_text(encoding="utf-8"))]
        )
        for payload in payloads:
            if not isinstance(payload, Mapping):
                continue
            case_id = _case_id(payload, file_path)
            events = _clinical_events(payload)
            if case_id is None or events is None:
                continue
            if case_id in records:
                raise ValueError(f"Duplicate clinical-event artifact for {case_id}: {file_path}")
            records[case_id] = events
    if not records:
        raise ValueError(f"No clinical_events artifacts found: {source}")
    return records


def load_gold(path: str | Path, *, case_ids: Sequence[str] = ()) -> dict[str, dict[str, Any]]:
    root = Path(path)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Fact-gold manifest does not exist: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = {value.strip() for value in case_ids if value.strip()}
    records: dict[str, dict[str, Any]] = {}
    for item in manifest.get("cases", []):
        case_id = str(item.get("case_id") or "")
        if selected and case_id not in selected:
            continue
        case_path = root / str(item.get("file") or "")
        if not case_path.is_file():
            raise ValueError(f"Missing fact-gold case: {case_path}")
        expected_hash = item.get("sha256")
        if expected_hash and hashlib.sha256(case_path.read_bytes()).hexdigest() != expected_hash:
            raise ValueError(f"Fact-gold checksum mismatch: {case_path}")
        record = json.loads(case_path.read_text(encoding="utf-8"))
        if record.get("case_id") != case_id or not isinstance(record.get("facts"), list):
            raise ValueError(f"Invalid fact-gold case: {case_path}")
        records[case_id] = record
    missing = sorted(selected - set(records))
    if missing:
        raise ValueError("Fact gold is unavailable for case IDs: " + ", ".join(missing))
    if not records:
        raise ValueError("Fact-gold selection is empty")
    return records


def _concepts(fact: Mapping[str, Any]) -> set[str]:
    values = [fact.get("concept", ""), *(fact.get("accepted_concepts") or [])]
    return {canonical(str(value)) for value in values if canonical(str(value))}


def _qualifier_surface_values(record: Mapping[str, Any]) -> list[str]:
    values: list[str] = []
    for item in record.get("qualifiers") or []:
        if not isinstance(item, Mapping):
            continue
        qualifier_type = str(item.get("type") or item.get("kind") or "")
        if qualifier_type not in CONCEPT_EXTERNAL_QUALIFIERS:
            continue
        for key in ("raw_value", "quote", "value"):
            value = item.get(key)
            if value not in (None, ""):
                values.append(str(value))
        normalized = item.get("normalized")
        if isinstance(normalized, Mapping) and normalized.get("value") not in (None, ""):
            values.append(str(normalized["value"]))
    return sorted(set(values), key=len, reverse=True)


def _without_external_qualifiers(value: str, record: Mapping[str, Any]) -> str:
    result = value
    for surface in _qualifier_surface_values(record):
        pattern = r"\s+".join(re.escape(part) for part in surface.split())
        result = re.sub(rf"(?<!\w){pattern}(?!\w)", " ", result, flags=re.IGNORECASE)
    return " ".join(result.split())


def _normalized_concept_value(value: Any, record: Mapping[str, Any]) -> str:
    event_type = str(record.get("event_type") or "")
    without_qualifiers = _without_external_qualifiers(str(value or ""), record)
    return canonical(canonicalize_concept(without_qualifiers, event_type))


def _normalized_concepts(fact: Mapping[str, Any]) -> set[str]:
    values = [fact.get("concept", ""), *(fact.get("accepted_concepts") or [])]
    return {
        _normalized_concept_value(value, fact)
        for value in values
        if _normalized_concept_value(value, fact)
    }


def _evidence_concepts(fact: Mapping[str, Any]) -> set[str]:
    """Return reference-owned concept surfaces usable for evidence recall."""

    values = [
        fact.get("concept", ""),
        *(fact.get("accepted_concepts") or []),
        fact.get("statement", ""),
        fact.get("source_quote", ""),
    ]
    return {
        _normalized_concept_value(value, fact)
        for value in values
        if _normalized_concept_value(value, fact)
    }


def _concept_tokens(value: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,/]\d+)*|[^\W\d_]+", value.casefold(), re.UNICODE))


def _concept_similarity(prediction: Mapping[str, Any], gold: Mapping[str, Any]) -> float:
    predicted = _normalized_concept_value(prediction.get("concept"), prediction)
    if not predicted:
        return 0.0
    predicted_tokens = _concept_tokens(predicted)
    best = 0.0
    for expected in _evidence_concepts(gold):
        expected_tokens = _concept_tokens(expected)
        token_f1 = (
            2 * len(predicted_tokens & expected_tokens) / (len(predicted_tokens) + len(expected_tokens))
            if predicted_tokens or expected_tokens
            else 0.0
        )
        best = max(best, difflib.SequenceMatcher(None, predicted, expected).ratio(), token_f1)
    return best


def _prediction_turn_indices(prediction: Mapping[str, Any]) -> set[int]:
    return {
        int(item["turn_index"])
        for item in prediction.get("evidence") or []
        if isinstance(item, Mapping) and item.get("turn_index") is not None
    }


def _gold_turn_indices(gold: Mapping[str, Any]) -> set[int]:
    support = gold.get("support")
    if not isinstance(support, Mapping):
        return set()
    return {int(value) for value in support.get("turn_indices") or []}


def _evidence_pair_weight(prediction: Mapping[str, Any], gold: Mapping[str, Any]) -> int:
    """Match a recalled concept only when it points to the same transcript turn.

    Event taxonomy is intentionally not a prerequisite here. ``concept_fact``
    and ``strict_semantic_fact`` continue to require the exact event type, while
    evidence recall measures whether the concept came from its reviewed turn.

    Cardinality is the first assignment priority. Among maximum-cardinality
    assignments, prefer release-attribute agreement, then concept similarity.
    """

    if not (_prediction_turn_indices(prediction) & _gold_turn_indices(gold)):
        return 0
    similarity = _concept_similarity(prediction, gold)
    if similarity < EVIDENCE_CONCEPT_SIMILARITY_THRESHOLD:
        return 0
    attributes = _attribute_matches(prediction, gold)
    release_attribute_matches = sum(
        attributes[name]
        for name in (
            "polarity",
            "temporal_status",
            "documentation_context",
            "verification_status",
        )
    ) + _qualifier_requirements_met(prediction, gold)
    return 100_000 + release_attribute_matches * 10_000 + round(similarity * 1_000)


def _evidence_semantic_pair_weight(prediction: Mapping[str, Any], gold: Mapping[str, Any]) -> int:
    """Require taxonomy agreement before comparing semantic attributes."""

    if prediction.get("event_type") != gold.get("event_type"):
        return 0
    return _evidence_pair_weight(prediction, gold)


def _normalized_value(value: Any) -> str:
    if isinstance(value, Mapping):
        return canonical(f"{value.get('value', '')} {value.get('unit') or ''}")
    return canonical(str(value or ""))


def _gold_qualifiers(fact: Mapping[str, Any]) -> Counter[tuple[str, str]]:
    return Counter(
        (str(item["type"]), canonical(f"{item['value']} {item.get('unit') or ''}"))
        for item in fact.get("qualifiers", [])
        if isinstance(item, Mapping)
    )


def _predicted_qualifiers(event: Mapping[str, Any]) -> Counter[tuple[str, str]]:
    result: Counter[tuple[str, str]] = Counter()
    for item in event.get("qualifiers") or []:
        if not isinstance(item, Mapping):
            continue
        qualifier_type = str(item.get("type") or item.get("kind") or "")
        normalized = item.get("normalized")
        value = (
            _normalized_value(normalized)
            if normalized is not None
            else canonical(str(item.get("raw_value") or item.get("quote") or ""))
        )
        result[(qualifier_type, value)] += 1
    return result


def _qualifier_requirements_met(prediction: Mapping[str, Any], gold: Mapping[str, Any]) -> bool:
    """Return whether every gold qualifier is present in the prediction.

    Extra transcript-grounded qualifiers are allowed because the reviewed gold
    records only the qualifiers retained by the ACI reference note.
    """

    predicted = _predicted_qualifiers(prediction)
    return all(predicted[key] >= count for key, count in _gold_qualifiers(gold).items())


def _attribute_matches(prediction: Mapping[str, Any], gold: Mapping[str, Any]) -> dict[str, bool]:
    return {
        "polarity": prediction.get("polarity") == gold.get("polarity"),
        "temporal_status": prediction.get("temporal_status") == gold.get("temporal_status"),
        "documentation_context": prediction.get("documentation_context") == gold.get("documentation_context"),
        "verification_status": prediction.get("verification_status") == gold.get("verification_status"),
        "qualifiers": _predicted_qualifiers(prediction) == _gold_qualifiers(gold),
    }


def _pair_weight(
    prediction: Mapping[str, Any],
    gold: Mapping[str, Any],
    *,
    normalized: bool = False,
) -> int:
    if prediction.get("event_type") != gold.get("event_type"):
        return 0
    prediction_concept = (
        _normalized_concept_value(prediction.get("concept"), prediction)
        if normalized
        else canonical(str(prediction.get("concept") or ""))
    )
    gold_concepts = _normalized_concepts(gold) if normalized else _concepts(gold)
    if prediction_concept not in gold_concepts:
        return 0
    attributes = _attribute_matches(prediction, gold)
    return 100 + sum(attributes.values()) + (100 if all(attributes.values()) else 0)


def _hungarian_max(weights: list[list[int]]) -> list[tuple[int, int]]:
    """Maximum-weight one-to-one assignment for a rectangular integer matrix."""

    if not weights or not weights[0]:
        return []
    rows, columns = len(weights), len(weights[0])
    size = max(rows, columns)
    maximum = max((max(row) for row in weights), default=0)
    costs = [[maximum for _ in range(size)] for _ in range(size)]
    for row in range(rows):
        for column in range(columns):
            costs[row][column] = maximum - weights[row][column]
    u = [0] * (size + 1)
    v = [0] * (size + 1)
    p = [0] * (size + 1)
    way = [0] * (size + 1)
    for row in range(1, size + 1):
        p[0] = row
        column0 = 0
        minimum = [10**12] * (size + 1)
        used = [False] * (size + 1)
        while True:
            used[column0] = True
            row0 = p[column0]
            delta = 10**12
            column1 = 0
            for column in range(1, size + 1):
                if used[column]:
                    continue
                current = costs[row0 - 1][column - 1] - u[row0] - v[column]
                if current < minimum[column]:
                    minimum[column] = current
                    way[column] = column0
                if minimum[column] < delta:
                    delta = minimum[column]
                    column1 = column
            for column in range(size + 1):
                if used[column]:
                    u[p[column]] += delta
                    v[column] -= delta
                else:
                    minimum[column] -= delta
            column0 = column1
            if p[column0] == 0:
                break
        while True:
            column1 = way[column0]
            p[column0] = p[column1]
            column0 = column1
            if column0 == 0:
                break
    assignment = [(p[column] - 1, column - 1) for column in range(1, size + 1) if p[column]]
    return [
        (row, column)
        for row, column in assignment
        if row < rows and column < columns and weights[row][column] > 0
    ]


def evaluate_case(predictions: list[dict[str, Any]], gold_case: Mapping[str, Any]) -> dict[str, Any]:
    gold_facts = gold_case["facts"]
    weights = [[_pair_weight(prediction, gold) for gold in gold_facts] for prediction in predictions]
    pairs = _hungarian_max(weights)
    normalized_weights = [
        [_pair_weight(prediction, gold, normalized=True) for gold in gold_facts]
        for prediction in predictions
    ]
    normalized_pairs = _hungarian_max(normalized_weights)
    evidence_pairs = _hungarian_max(
        [[_evidence_pair_weight(prediction, gold) for gold in gold_facts] for prediction in predictions]
    )
    evidence_semantic_pairs = _hungarian_max(
        [
            [_evidence_semantic_pair_weight(prediction, gold) for gold in gold_facts]
            for prediction in predictions
        ]
    )
    strict_pairs = [
        (left, right)
        for left, right in pairs
        if all(_attribute_matches(predictions[left], gold_facts[right]).values())
    ]
    attributes = {
        name: sum(_attribute_matches(predictions[left], gold_facts[right])[name] for left, right in pairs)
        for name in SEMANTIC_ATTRIBUTES
    }
    matched_predictions = {left for left, _ in pairs}
    matched_gold = {right for _, right in pairs}
    supported_indices = [
        index for index, fact in enumerate(gold_facts) if _is_transcript_supported(fact)
    ]
    supported_facts = [gold_facts[index] for index in supported_indices]
    supported_weights = [
        [_pair_weight(prediction, gold, normalized=True) for gold in supported_facts]
        for prediction in predictions
    ]
    supported_pairs = _hungarian_max(supported_weights)
    supported_attributes = {
        name: sum(
            _attribute_matches(predictions[left], supported_facts[right])[name]
            for left, right in supported_pairs
        )
        for name in SEMANTIC_ATTRIBUTES
    }
    evidence_attributes = {
        name: sum(
            _attribute_matches(predictions[left], gold_facts[right])[name]
            for left, right in evidence_semantic_pairs
        )
        for name in SEMANTIC_ATTRIBUTES
        if name != "qualifiers"
    }
    evidence_attributes["qualifier_requirement_coverage"] = sum(
        _qualifier_requirements_met(predictions[left], gold_facts[right])
        for left, right in evidence_semantic_pairs
    )
    return {
        "case_id": gold_case["case_id"],
        "split": gold_case["split"],
        "counts": {
            "predicted": len(predictions),
            "gold": len(gold_facts),
            "non_clinical_gold": sum(
                str(fact.get("event_type") or "") not in RELEASE_CLINICAL_EVENT_TYPES
                for fact in gold_facts
            ),
            "concept_matches": len(pairs),
            "strict_matches": len(strict_pairs),
            "normalized_concept_matches": len(normalized_pairs),
            "evidence_aligned_matches": len(evidence_pairs),
            "evidence_semantic_matches": len(evidence_semantic_pairs),
        },
        "concept_fact": _overlap(len(pairs), len(predictions), len(gold_facts)),
        "normalized_concept_fact": _overlap(len(normalized_pairs), len(predictions), len(gold_facts)),
        "strict_semantic_fact": _overlap(len(strict_pairs), len(predictions), len(gold_facts)),
        "attribute_matches": attributes,
        "transcript_supported": {
            "available": bool(supported_facts),
            "matched": len(supported_pairs),
            "gold": len(supported_facts),
            "recall": _ratio(len(supported_pairs), len(supported_facts), empty=0.0) if supported_facts else None,
            "attribute_matches": supported_attributes,
            "attribute_accuracy_on_normalized_matches": {
                name: _ratio(count, len(supported_pairs), empty=0.0) if supported_pairs else None
                for name, count in supported_attributes.items()
            },
            "evidence_aligned": {
                "matched": len(evidence_pairs),
                "semantic_matched": len(evidence_semantic_pairs),
                "gold": len(gold_facts),
                "recall": _ratio(len(evidence_pairs), len(gold_facts), empty=0.0),
                "attribute_matches": evidence_attributes,
                "attribute_accuracy": {
                    name: _ratio(count, len(evidence_semantic_pairs), empty=0.0)
                    if evidence_semantic_pairs
                    else None
                    for name, count in evidence_attributes.items()
                },
            },
        },
        "unmatched_prediction_indices": sorted(set(range(len(predictions))) - matched_predictions),
        "unmatched_gold_fact_ids": [
            gold_facts[index]["fact_id"] for index in range(len(gold_facts)) if index not in matched_gold
        ],
        "matches": [
            {
                "prediction_index": left,
                "gold_fact_id": gold_facts[right]["fact_id"],
                "strict": (left, right) in strict_pairs,
                "attributes": _attribute_matches(predictions[left], gold_facts[right]),
            }
            for left, right in pairs
        ],
    }


def _is_transcript_supported(fact: Mapping[str, Any]) -> bool:
    support = fact.get("support")
    if isinstance(support, str):
        return support == "transcript_supported"
    if isinstance(support, Mapping):
        return support.get("kind") == "transcript_supported"
    return False


def _aggregate(reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    predicted = sum(report["counts"]["predicted"] for report in reports)
    gold = sum(report["counts"]["gold"] for report in reports)
    concept = sum(report["counts"]["concept_matches"] for report in reports)
    normalized_concept = sum(report["counts"]["normalized_concept_matches"] for report in reports)
    strict = sum(report["counts"]["strict_matches"] for report in reports)
    non_clinical_gold = sum(report["counts"]["non_clinical_gold"] for report in reports)
    attributes = {
        name: sum(report["attribute_matches"][name] for report in reports) for name in SEMANTIC_ATTRIBUTES
    }
    supported_gold = sum(report["transcript_supported"]["gold"] for report in reports)
    supported_matches = sum(report["transcript_supported"]["matched"] for report in reports)
    supported_attributes = {
        name: sum(report["transcript_supported"]["attribute_matches"][name] for report in reports)
        for name in SEMANTIC_ATTRIBUTES
    }
    evidence_matches = sum(report["counts"]["evidence_aligned_matches"] for report in reports)
    evidence_semantic_matches = sum(
        report["counts"]["evidence_semantic_matches"] for report in reports
    )
    evidence_attributes = {
        name: sum(report["transcript_supported"]["evidence_aligned"]["attribute_matches"][name] for report in reports)
        for name in (
            "polarity",
            "temporal_status",
            "documentation_context",
            "verification_status",
            "qualifier_requirement_coverage",
        )
    }
    evidence_accuracy = {
        name: _ratio(count, evidence_semantic_matches, empty=0.0)
        if evidence_semantic_matches
        else None
        for name, count in evidence_attributes.items()
    }
    evidence_recall = _ratio(evidence_matches, supported_gold, empty=0.0) if supported_gold else None
    score_components = [evidence_recall, *evidence_accuracy.values()]
    clinical_score = (
        round(sum(float(value) for value in score_components) / len(score_components), 6)
        if all(value is not None for value in score_components)
        else None
    )
    return {
        "support": len(reports),
        "release_scope": {
            "clinical_gold": gold - non_clinical_gold,
            "non_clinical_gold": non_clinical_gold,
        },
        "concept_fact": _overlap(concept, predicted, gold),
        "normalized_concept_fact": _overlap(normalized_concept, predicted, gold),
        "strict_semantic_fact": _overlap(strict, predicted, gold),
        "attribute_accuracy_on_concept_matches": {
            name: _ratio(count, concept, empty=1.0) for name, count in attributes.items()
        },
        "unmatched_prediction_rate": _ratio(predicted - concept, predicted, empty=0.0),
        "gold_omission_rate": _ratio(gold - concept, gold, empty=0.0),
        "transcript_supported": {
            "available": supported_gold > 0,
            "matched": supported_matches,
            "gold": supported_gold,
            "unreviewed_gold": gold - supported_gold,
            "normalized_recall": _ratio(supported_matches, supported_gold, empty=0.0) if supported_gold else None,
            "attribute_accuracy_on_normalized_matches": {
                name: _ratio(count, supported_matches, empty=0.0) if supported_matches else None
                for name, count in supported_attributes.items()
            },
            "evidence_aligned": {
                "matched": evidence_matches,
                "semantic_matched": evidence_semantic_matches,
                "gold": supported_gold,
                "recall": evidence_recall,
                "attribute_accuracy": evidence_accuracy,
            },
            "clinical_score": clinical_score,
        },
    }


def _release_gate(overall: Mapping[str, Any], alignment: Mapping[str, Any]) -> dict[str, Any]:
    supported = overall["transcript_supported"]
    evidence = supported["evidence_aligned"]
    attributes = evidence["attribute_accuracy"]
    eligible = (
        bool(supported["available"])
        and supported["unreviewed_gold"] == 0
        and overall["release_scope"]["non_clinical_gold"] == 0
        and alignment["coverage"] == 1.0
    )
    checks = {
        "prediction_case_coverage": {
            "passed": alignment["coverage"] == 1.0,
            "observed": alignment["coverage"],
            "required": 1.0,
        },
        "reviewed_gold_available": {
            "passed": bool(supported["available"]),
            "observed": supported["gold"],
            "required": ">0",
        },
        "all_release_gold_transcript_supported": {
            "passed": supported["unreviewed_gold"] == 0,
            "observed_unreviewed": supported["unreviewed_gold"],
            "required": 0,
        },
        "clinical_facts_only": {
            "passed": overall["release_scope"]["non_clinical_gold"] == 0,
            "observed_non_clinical": overall["release_scope"]["non_clinical_gold"],
            "required": 0,
        },
        "clinical_score": {
            "passed": supported["clinical_score"] is not None
            and supported["clinical_score"] >= RELEASE_THRESHOLDS["clinical_score"],
            "observed": supported["clinical_score"],
            "required": RELEASE_THRESHOLDS["clinical_score"],
        },
        "evidence_aligned_recall": {
            "passed": evidence["recall"] is not None
            and evidence["recall"] >= RELEASE_THRESHOLDS["evidence_aligned_recall"],
            "observed": evidence["recall"],
            "required": RELEASE_THRESHOLDS["evidence_aligned_recall"],
        },
        "polarity_accuracy": {
            "passed": attributes["polarity"] is not None
            and attributes["polarity"] >= RELEASE_THRESHOLDS["polarity_accuracy"],
            "observed": attributes["polarity"],
            "required": RELEASE_THRESHOLDS["polarity_accuracy"],
        },
        "qualifier_requirement_coverage": {
            "passed": attributes["qualifier_requirement_coverage"] is not None
            and attributes["qualifier_requirement_coverage"]
            >= RELEASE_THRESHOLDS["qualifier_requirement_coverage"],
            "observed": attributes["qualifier_requirement_coverage"],
            "required": RELEASE_THRESHOLDS["qualifier_requirement_coverage"],
        },
    }
    passed = eligible and all(check["passed"] for check in checks.values())
    return {
        "profile": "transcript-supported-clinical-fact-v2",
        "eligible": eligible,
        "passed": passed,
        "status": "pass" if passed else "fail" if eligible else "ineligible",
        "checks": checks,
    }


def evaluate(
    gold: Mapping[str, dict[str, Any]],
    predictions: Mapping[str, list[dict[str, Any]]],
    *,
    include_cases: bool,
) -> dict[str, Any]:
    missing = sorted(set(gold) - set(predictions))
    extra = sorted(set(predictions) - set(gold))
    case_reports = [evaluate_case(predictions.get(case_id, []), case) for case_id, case in gold.items()]
    by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for report in case_reports:
        by_split[report["split"]].append(report)
    overall = _aggregate(case_reports)
    alignment = {
        "gold_cases": len(gold),
        "prediction_cases": len(predictions),
        "matched_cases": len(gold) - len(missing),
        "coverage": round((len(gold) - len(missing)) / len(gold), 6) if gold else 1.0,
        "missing_case_ids": missing,
        "extra_case_ids": extra,
    }
    result: dict[str, Any] = {
        "schema_version": "2.0",
        "benchmark_id": "aci-bench-vi-fact",
        "metric_suite": "structured-clinical-fact-v2",
        "metric_definition": {
            "concept_fact": "One-to-one exact canonical concept+event_type matching; accepted_concepts are gold aliases.",
            "normalized_concept_fact": "One-to-one event_type+code-owned canonical concept matching; no specificity is invented.",
            "transcript_supported": "Normalized recall and attribute accuracy restricted to gold facts explicitly marked transcript_supported.",
            "evidence_aligned": "Gold concept coverage grounded to the same transcript turn; event taxonomy is evaluated separately by concept_fact and strict_semantic_fact (reference-owned concept/statement/source-quote similarity >= 0.35). Semantic attribute accuracy uses the taxonomy-aligned evidence subset.",
            "clinical_score": "Unweighted mean of evidence-aligned recall and taxonomy-aligned polarity, temporality, documentation context, verification and required-qualifier coverage.",
            "strict_semantic_fact": "Concept match plus exact polarity, temporality, documentation context, verification and qualifier multiset.",
            "not_used": "No sentence token-overlap, ROUGE, embedding similarity or model-as-judge is used.",
            "scope_caveat": "Unmatched predictions are relative to the ACI reference note and are not automatically transcript-unsupported hallucinations.",
        },
        "alignment": alignment,
        "summary": {
            "overall": overall,
            "by_split": {split: _aggregate(items) for split, items in sorted(by_split.items())},
        },
        "release_gate": _release_gate(overall, alignment),
    }
    if include_cases:
        result["cases"] = case_reports
    return result


def run(
    *,
    gold: str | Path,
    predictions: str | Path,
    output: str | Path,
    case_ids: Sequence[str] = (),
    include_cases: bool = True,
    require_full_coverage: bool = True,
) -> dict[str, Any]:
    prediction_records = load_predictions(predictions)
    selected_case_ids = list(case_ids) or sorted(prediction_records)
    gold_records = load_gold(gold, case_ids=selected_case_ids)
    report = evaluate(gold_records, prediction_records, include_cases=include_cases)
    if require_full_coverage and report["alignment"]["coverage"] != 1.0:
        missing = ", ".join(report["alignment"]["missing_case_ids"])
        raise ValueError(f"Structured fact prediction coverage is incomplete: {missing}")
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate structured clinical events against ACI-Bench VI fact gold.")
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--include-cases", action="store_true")
    parser.add_argument("--allow-partial-coverage", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = run(
            gold=args.gold,
            predictions=args.predictions,
            output=args.output,
            case_ids=args.case_id,
            include_cases=args.include_cases,
            require_full_coverage=not args.allow_partial_coverage,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({"status": "ok", "output": str(args.output), "overall": report["summary"]["overall"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
