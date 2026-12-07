"""Aggregate judge verdicts into reportable rates.

Every rate here is *advisory*.  Each block carries ``llm_judged: true``, the
identity of the model that produced it, and a reliability block, because a
number a model produced must never be read like a deterministic one -- and a
block lifted out of the report has to keep saying which model stands behind it.  Where a rate could
be inflated by a model that simply failed to answer, the unanswered items are
excluded from the denominator and reported as coverage instead of being
silently folded in.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

from src.evaluation.models import HallucinationRecord, JudgeModel, SeverityRecord

# Default floor, overridable from src/evaluation/judge.yaml. Below this, two
# judges disagree often enough that the rates are not reportable as findings.
# Landis & Koch call 0.61-0.80 "substantial"; anything less is a signal to fix
# the prompt or the task, not to publish the number.
MIN_REPORTABLE_KAPPA = 0.6


def _rounded(value: float) -> float:
    return round(float(value), 6)


def _ratio(numerator: int, denominator: int) -> float | None:
    return _rounded(numerator / denominator) if denominator else None


def hallucination_metrics(
    records: Sequence[HallucinationRecord],
    *,
    judge: JudgeModel,
) -> dict[str, object]:
    """Rates over the statements the judge actually answered."""

    judged = [record for record in records if record.status == "judged"]
    counts = Counter(record.verdict for record in judged)
    contradicted = counts["contradicted"]
    unverifiable = counts["unverifiable"]
    supported = counts["supported"]
    unverified_evidence = sum(
        1 for record in judged if record.verdict in {"supported", "contradicted"} and not record.evidence_verified
    )
    return {
        "llm_judged": True,
        "judge": judge.as_dict(),
        "counts": {
            "statements": len(records),
            "judged": len(judged),
            "missing_response": len(records) - len(judged),
            "supported": supported,
            "contradicted": contradicted,
            "unverifiable": unverifiable,
        },
        "judged_coverage": _ratio(len(judged), len(records)),
        # Both non-supported verdicts count as hallucination, but they are not
        # the same failure: "contradicted" means the transcript says otherwise,
        # "unverifiable" means it says nothing. Reported separately on purpose.
        "hallucination_rate": _ratio(contradicted + unverifiable, len(judged)),
        "contradicted_rate": _ratio(contradicted, len(judged)),
        "unverifiable_rate": _ratio(unverifiable, len(judged)),
        # A verdict whose citation is absent from the transcript is the judge
        # hallucinating about hallucination. High values invalidate the run.
        "unverified_evidence_rate": _ratio(unverified_evidence, supported + contradicted),
        "by_confidence": {
            level: sum(1 for record in judged if record.confidence == level) for level in ("high", "medium", "low")
        },
    }


def severity_metrics(
    records: Sequence[SeverityRecord],
    evaluated_facts: int,
    *,
    judge: JudgeModel,
) -> dict[str, object]:
    """Rates over detected mismatches, plus the headline critical-error rate.

    ``evaluated_facts`` is the predicted-fact total from the fact_gold report, so
    ``critical_error_rate`` shares a denominator with ``concept_fact`` precision
    and the two can be read side by side.
    """

    judged = [record for record in records if record.status == "judged"]
    counts = Counter(record.severity for record in judged)
    by_type: dict[str, dict[str, int]] = {}
    for record in judged:
        bucket = by_type.setdefault(record.mismatch_type, {"critical": 0, "moderate": 0, "minor": 0})
        if record.severity is not None:
            bucket[record.severity] += 1
    return {
        "llm_judged": True,
        "judge": judge.as_dict(),
        "counts": {
            "mismatches": len(records),
            "judged": len(judged),
            "missing_response": len(records) - len(judged),
            "critical": counts["critical"],
            "moderate": counts["moderate"],
            "minor": counts["minor"],
            "evaluated_facts": evaluated_facts,
        },
        "judged_coverage": _ratio(len(judged), len(records)),
        "critical_error_rate": _ratio(counts["critical"], evaluated_facts),
        "critical_share_of_mismatches": _ratio(counts["critical"], len(judged)),
        "by_mismatch_type": by_type,
    }


def cohens_kappa(primary: Sequence[str], secondary: Sequence[str]) -> float | None:
    """Chance-corrected agreement between two judges over the same items.

    Returns ``1.0`` when both judges are constant and identical: perfect
    agreement on a degenerate label distribution is still perfect agreement, and
    the usual ``0/0`` would otherwise read as total disagreement.
    """

    if len(primary) != len(secondary):
        raise ValueError("Kappa requires one label per judge for the same items")
    total = len(primary)
    if total == 0:
        return None
    observed = sum(1 for left, right in zip(primary, secondary, strict=True) if left == right) / total
    primary_counts = Counter(primary)
    secondary_counts = Counter(secondary)
    expected = sum(
        (primary_counts[label] / total) * (secondary_counts[label] / total) for label in set(primary) | set(secondary)
    )
    if expected == 1.0:
        return 1.0 if observed == 1.0 else 0.0
    return _rounded((observed - expected) / (1 - expected))


def _paired_labels(
    primary: Mapping[str, str],
    secondary: Mapping[str, str],
) -> tuple[list[str], list[str], list[str]]:
    shared = sorted(set(primary) & set(secondary))
    return [primary[key] for key in shared], [secondary[key] for key in shared], shared


def hallucination_agreement(
    primary: Sequence[HallucinationRecord],
    secondary: Sequence[HallucinationRecord],
    *,
    primary_judge: JudgeModel,
    secondary_judge: JudgeModel,
    min_reportable_kappa: float = MIN_REPORTABLE_KAPPA,
) -> dict[str, object]:
    left, right, shared = _paired_labels(
        {f"{record.case_id}:{record.fact_id}": record.verdict for record in primary if record.status == "judged"},
        {f"{record.case_id}:{record.fact_id}": record.verdict for record in secondary if record.status == "judged"},
    )
    return _reliability(left, right, len(shared), primary_judge, secondary_judge, min_reportable_kappa)


def severity_agreement(
    primary: Sequence[SeverityRecord],
    secondary: Sequence[SeverityRecord],
    *,
    primary_judge: JudgeModel,
    secondary_judge: JudgeModel,
    min_reportable_kappa: float = MIN_REPORTABLE_KAPPA,
) -> dict[str, object]:
    left, right, shared = _paired_labels(
        {record.mismatch_id: record.severity for record in primary if record.severity is not None},
        {record.mismatch_id: record.severity for record in secondary if record.severity is not None},
    )
    return _reliability(left, right, len(shared), primary_judge, secondary_judge, min_reportable_kappa)


def _reliability(
    left: Sequence[str],
    right: Sequence[str],
    compared: int,
    primary_judge: JudgeModel,
    secondary_judge: JudgeModel,
    min_reportable_kappa: float,
) -> dict[str, object]:
    kappa = cohens_kappa(left, right)
    agreement = _ratio(sum(1 for a, b in zip(left, right, strict=True) if a == b), compared)
    reportable = kappa is not None and kappa >= min_reportable_kappa
    return {
        "judges": {"primary": primary_judge.as_dict(), "secondary": secondary_judge.as_dict()},
        "compared_items": compared,
        "raw_agreement": agreement,
        "cohens_kappa": kappa,
        "min_reportable_kappa": min_reportable_kappa,
        "reportable": reportable,
        "note": (
            "Inter-judge agreement is substantial; rates may be reported as advisory findings."
            if reportable
            else "Low inter-judge agreement. Treat every rate in this report as diagnostic only, "
            "do not quote it as a benchmark result."
        ),
    }
