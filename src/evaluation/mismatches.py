"""Turn a fact_gold report into severity-judge inputs.

The judge is never asked to *find* an error.  Every mismatch here was already
decided by ``benchmarks.metrics.fact_gold``; the model only labels how dangerous
each one is.  Keeping detection deterministic is what stops a non-deterministic
model from inventing findings that nothing can reproduce.

Input is the JSON report produced by ``fact_gold`` with ``--include-cases``, not
the evaluator module: ``src`` must not import ``benchmarks``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.evaluation.artifacts import event_statement
from src.evaluation.models import MismatchType

_ATTRIBUTE_MISMATCH: dict[str, MismatchType] = {
    "polarity": "wrong_polarity",
    "temporal_status": "wrong_temporal_status",
    "documentation_context": "wrong_documentation_context",
    "verification_status": "wrong_verification_status",
    "qualifiers": "wrong_qualifiers",
}


@dataclass(frozen=True, slots=True)
class Mismatch:
    """One already-detected divergence awaiting a severity label."""

    mismatch_id: str
    case_id: str
    mismatch_type: MismatchType
    gold_statement: str | None
    predicted_statement: str | None
    detail: dict[str, str] | None


def load_fact_metrics(path: str | Path) -> dict[str, Any]:
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(report.get("cases"), list):
        raise ValueError(
            f"Fact-metrics report has no per-case diagnostics: {path}. Re-run fact_gold with --include-cases."
        )
    return report


def _qualifier_summary(record: Mapping[str, Any], key: str) -> str:
    qualifiers = record.get(key) or []
    values = [
        f"{item.get('type')}={(item.get('normalized') or {}).get('value') or item.get('raw_value') or item.get('value')}"
        for item in qualifiers
        if isinstance(item, Mapping)
    ]
    return "; ".join(values) if values else "(không có)"


def _attribute_values(prediction: Mapping[str, Any], gold: Mapping[str, Any], attribute: str) -> dict[str, str]:
    if attribute == "qualifiers":
        return {
            "gold_value": _qualifier_summary(gold, "qualifiers"),
            "predicted_value": _qualifier_summary(prediction, "qualifiers"),
        }
    return {
        "gold_value": str(gold.get(attribute) or "(không có)"),
        "predicted_value": str(prediction.get(attribute) or "(không có)"),
    }


def collect_mismatches(
    report: Mapping[str, Any],
    gold: Mapping[str, dict[str, Any]],
    predictions: Mapping[str, list[dict[str, Any]]],
) -> list[Mismatch]:
    """Flatten every per-case diagnostic into judgeable mismatch records."""

    mismatches: list[Mismatch] = []
    for case in report["cases"]:
        case_id = str(case.get("case_id") or "")
        gold_case = gold.get(case_id)
        predicted_events = predictions.get(case_id, [])
        if gold_case is None:
            continue
        gold_by_id = {str(fact.get("fact_id")): fact for fact in gold_case.get("facts", [])}

        for index in case.get("unmatched_prediction_indices", []):
            if not 0 <= index < len(predicted_events):
                continue
            mismatches.append(
                Mismatch(
                    mismatch_id=f"{case_id}:unmatched_prediction:{index}",
                    case_id=case_id,
                    mismatch_type="unmatched_prediction",
                    gold_statement=None,
                    predicted_statement=event_statement(predicted_events[index]),
                    detail=None,
                )
            )

        for fact_id in case.get("unmatched_gold_fact_ids", []):
            gold_fact = gold_by_id.get(str(fact_id))
            if gold_fact is None:
                continue
            mismatches.append(
                Mismatch(
                    mismatch_id=f"{case_id}:gold_omission:{fact_id}",
                    case_id=case_id,
                    mismatch_type="gold_omission",
                    gold_statement=str(gold_fact.get("statement") or gold_fact.get("concept") or ""),
                    predicted_statement=None,
                    detail={"section": str(gold_fact.get("section") or "")},
                )
            )

        for match in case.get("matches", []):
            index = match.get("prediction_index")
            gold_fact = gold_by_id.get(str(match.get("gold_fact_id")))
            if gold_fact is None or not isinstance(index, int) or not 0 <= index < len(predicted_events):
                continue
            prediction = predicted_events[index]
            for attribute, agreed in (match.get("attributes") or {}).items():
                mismatch_type = _ATTRIBUTE_MISMATCH.get(attribute)
                if agreed or mismatch_type is None:
                    continue
                mismatches.append(
                    Mismatch(
                        mismatch_id=f"{case_id}:{mismatch_type}:{match.get('gold_fact_id')}",
                        case_id=case_id,
                        mismatch_type=mismatch_type,
                        gold_statement=str(gold_fact.get("statement") or gold_fact.get("concept") or ""),
                        predicted_statement=event_statement(prediction),
                        detail=_attribute_values(prediction, gold_fact, attribute),
                    )
                )
    return mismatches


def evaluated_fact_count(report: Mapping[str, Any]) -> int:
    """Denominator for the critical-error rate.

    Uses the same predicted-fact total that ``concept_fact`` precision divides
    by, so the rate can be read next to the deterministic metrics without
    silently changing scope.
    """

    return int(report["summary"]["overall"]["concept_fact"]["predicted"])
