"""Aggregate run-local LLM usage and end-to-end SOAP case latency."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from statistics import fmean
from typing import Any

import yaml

PROVIDER_ALIASES = {
    "openaiprovider": "openai",
    "geminiprovider": "gemini",
    "groqprovider": "groq",
    "openrouterprovider": "openrouter",
}
LATENCY_GATE_THRESHOLD_MS = 30_000.0


def _rounded(value: float) -> float:
    return round(float(value), 6)


def _load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    source = Path(path)
    if not source.is_file():
        raise ValueError(f"JSONL input does not exist: {source}")
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSONL at {source}:{line_number}: {error}") from error
        if not isinstance(record, dict):
            raise ValueError(f"JSONL record must be an object at {source}:{line_number}")
        records.append(record)
    return records


def _canonical_provider(value: object) -> str:
    provider = str(value or "unknown").strip().casefold()
    return PROVIDER_ALIASES.get(provider, provider)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    result = int(value)
    if result < 0:
        raise ValueError("Token counts must be non-negative")
    return result


def _normalize_usage(record: dict[str, Any], index: int) -> dict[str, Any]:
    is_v2 = str(record.get("schema_version", "1.0")).startswith("2")
    input_tokens = _optional_int(record.get("input_tokens") if is_v2 else record.get("prompt_tokens"))
    output_tokens = _optional_int(record.get("output_tokens") if is_v2 else record.get("completion_tokens"))
    cached_tokens = _optional_int(record.get("cached_input_tokens", 0))
    if input_tokens is not None and cached_tokens is not None and cached_tokens > input_tokens:
        raise ValueError(f"cached_input_tokens exceeds input_tokens at usage record {index}")
    requested_model = str(record.get("requested_model") or record.get("model") or "unknown")
    return {
        "raw_record_index": index,
        "schema_version": "2.0" if is_v2 else "1.0",
        "benchmark_run_id": record.get("benchmark_run_id"),
        "case_id": str(record.get("case_id") or "__uncorrelated__"),
        "logical_request_id": str(record.get("logical_request_id") or f"legacy-{index}"),
        "stage": str(record.get("stage") or "unknown"),
        "purpose": str(record.get("purpose") or "unknown"),
        "provider": _canonical_provider(record.get("provider")),
        "requested_model": requested_model,
        "response_model": record.get("response_model"),
        "provider_sequence": int(record.get("provider_sequence", 1)),
        "attempt_index": int(record.get("attempt_index") or record.get("attempts") or 1),
        "status": str(record.get("status") or "success"),
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "token_source": str(record.get("token_source") or ("provider" if is_v2 else "legacy")),
        "latency_ms": float(record["latency_ms"]) if record.get("latency_ms") is not None else None,
        "error_type": record.get("error_type"),
    }


def load_pricing(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise ValueError(f"Pricing input does not exist: {source}")
    payload = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), dict):
        raise ValueError("Pricing file must contain a models mapping")
    if payload.get("currency") != "USD":
        raise ValueError("Benchmark pricing currency must be USD")
    return payload


def _price_attempt(attempt: dict[str, Any], pricing: dict[str, Any]) -> tuple[float | None, str | None]:
    if attempt["input_tokens"] is None or attempt["output_tokens"] is None:
        return None, None
    key = f"{attempt['provider']}/{attempt['requested_model']}"
    rate = pricing["models"].get(key)
    if not isinstance(rate, dict):
        return None, key
    cached = attempt["cached_input_tokens"] or 0
    uncached = attempt["input_tokens"] - cached
    cost = (
        uncached * float(rate["input_per_1m"])
        + cached * float(rate.get("cached_input_per_1m", rate["input_per_1m"]))
        + attempt["output_tokens"] * float(rate["output_per_1m"])
    ) / 1_000_000
    return _rounded(cost), None


def nearest_rank(values: Sequence[float], percentile: float) -> float | None:
    if not values:
        return None
    if not 0 < percentile <= 1:
        raise ValueError("percentile must be in (0, 1]")
    ordered = sorted(float(value) for value in values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def _distribution(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"mean": None, "p50": None, "p95": None}
    return {
        "mean": _rounded(fmean(values)),
        "p50": _rounded(nearest_rank(values, 0.50) or 0.0),
        "p95": _rounded(nearest_rank(values, 0.95) or 0.0),
    }


def _aggregate_attempts(attempts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    latencies = [attempt["latency_ms"] for attempt in attempts if attempt["latency_ms"] is not None]
    costs = [attempt["cost_usd"] for attempt in attempts if attempt["cost_usd"] is not None]
    return {
        "attempt_count": len(attempts),
        "request_count": len(attempts),
        "logical_request_count": len({attempt["logical_request_id"] for attempt in attempts}),
        "input_tokens": sum(attempt["input_tokens"] or 0 for attempt in attempts),
        "cached_input_tokens": sum(attempt["cached_input_tokens"] or 0 for attempt in attempts),
        "output_tokens": sum(attempt["output_tokens"] or 0 for attempt in attempts),
        "total_tokens": sum((attempt["input_tokens"] or 0) + (attempt["output_tokens"] or 0) for attempt in attempts),
        "known_cost_usd": _rounded(sum(costs)),
        "latency_ms": _distribution(latencies),
        "llm_latency_sum_ms": _rounded(sum(latencies)),
        "retry_attempts": sum(attempt["attempt_index"] > 1 for attempt in attempts),
        "fallback_attempts": sum(attempt["provider_sequence"] > 1 for attempt in attempts),
        "unknown_billing_attempts": sum(attempt["cost_usd"] is None for attempt in attempts),
    }


def _load_timings(path: str | Path) -> list[dict[str, Any]]:
    records = _load_jsonl(path)
    seen: set[str] = set()
    for record in records:
        case_id = str(record.get("case_id") or "")
        if not case_id or case_id in seen:
            raise ValueError(f"Timing records require unique non-empty case_id: {case_id!r}")
        if record.get("end_to_end_latency_ms") is None or float(record["end_to_end_latency_ms"]) < 0:
            raise ValueError(f"Timing record {case_id} has invalid end_to_end_latency_ms")
        seen.add(case_id)
    return records


def _timing_gate_reasons(timing: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if str(timing.get("status", "unknown")).casefold() != "success":
        reasons.append("case_execution_failed")
    if timing.get("output_kind") != "final":
        reasons.append("safe_partial" if timing.get("output_kind") == "safe_partial" else "no_final_output")
    if timing.get("generated_soap") is False:
        reasons.append("empty_soap_placeholder")
    raw_issue_count = timing.get("critical_coverage_issue_count", 0)
    try:
        critical_issue_count = max(0, int(raw_issue_count or 0))
    except (TypeError, ValueError):
        critical_issue_count = 1
    if critical_issue_count:
        reasons.append("critical_coverage_issue")
    return reasons


def _delta(current: float | None, baseline: float | None) -> dict[str, float | None]:
    if current is None or baseline is None:
        return {"absolute": None, "percent": None}
    absolute = current - baseline
    percent = absolute / baseline * 100 if baseline else None
    return {"absolute": _rounded(absolute), "percent": _rounded(percent) if percent is not None else None}


def _baseline_comparison(report: dict[str, Any], baseline_path: str | Path | None) -> dict[str, Any] | None:
    if baseline_path is None:
        return None
    baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    reasons: list[str] = []
    if sorted(report["case_ids"]) != sorted(baseline.get("case_ids", [])):
        reasons.append("case_ids_mismatch")
    if report["pricing"]["pricing_version"] != baseline.get("pricing", {}).get("pricing_version"):
        reasons.append("pricing_version_mismatch")
    if (
        report["overall"]["cost_completeness"] == "incomplete"
        or baseline.get("overall", {}).get("cost_completeness") == "incomplete"
    ):
        reasons.append("incomplete_cost")
    if reasons:
        return {"comparable": False, "reasons": reasons}
    current_overall = report["overall"]
    baseline_overall = baseline["overall"]
    return {
        "comparable": True,
        "baseline": str(baseline_path),
        "delta": {
            "total_cost_usd": _delta(current_overall["total_cost_usd"], baseline_overall["total_cost_usd"]),
            "mean_cost_per_case_usd": _delta(
                current_overall["cost_per_case_usd"]["mean"], baseline_overall["cost_per_case_usd"]["mean"]
            ),
            "e2e_latency_p50_ms": _delta(
                current_overall["end_to_end_latency_ms"]["p50"], baseline_overall["end_to_end_latency_ms"]["p50"]
            ),
            "e2e_latency_p95_ms": _delta(
                current_overall["end_to_end_latency_ms"]["p95"], baseline_overall["end_to_end_latency_ms"]["p95"]
            ),
        },
    }


def evaluate(
    usage_records: Sequence[dict[str, Any]],
    timing_records: Sequence[dict[str, Any]],
    pricing: dict[str, Any],
    *,
    baseline: str | Path | None = None,
    phase_records: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    validation_errors: list[str] = []
    attempts: list[dict[str, Any]] = []
    missing_pricing: set[str] = set()
    for index, raw in enumerate(usage_records, 1):
        attempt = _normalize_usage(raw, index)
        cost, missing_key = _price_attempt(attempt, pricing)
        attempt["cost_usd"] = cost
        attempts.append(attempt)
        if missing_key is not None:
            missing_pricing.add(missing_key)
    if missing_pricing:
        validation_errors.append("Missing pricing for observed model(s): " + ", ".join(sorted(missing_pricing)))

    timings = {str(record["case_id"]): record for record in timing_records}
    phases_by_case: dict[str, dict[str, float]] = defaultdict(dict)
    phase_latencies: dict[str, list[float]] = defaultdict(list)
    for index, record in enumerate(phase_records, 1):
        case_id = str(record.get("case_id") or "")
        phase = str(record.get("phase") or "")
        latency = record.get("wall_latency_ms")
        if not case_id or not phase or latency is None or float(latency) < 0:
            validation_errors.append(f"Invalid phase timing record: {index}")
            continue
        if case_id not in timings:
            validation_errors.append(f"Phase timing references case without timing: {case_id}")
            continue
        value = float(latency)
        phases_by_case[case_id][phase] = phases_by_case[case_id].get(phase, 0.0) + value
        phase_latencies[phase].append(value)
    attempts_by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for attempt in attempts:
        attempts_by_case[attempt["case_id"]].append(attempt)
        if attempt["case_id"] not in timings:
            validation_errors.append(f"Usage record references case without timing: {attempt['case_id']}")

    cases: dict[str, Any] = {}
    case_costs: list[float] = []
    e2e_latencies: list[float] = []
    eligible_e2e_latencies: list[float] = []
    latency_gate_ineligible: dict[str, list[str]] = {}
    for case_id, timing in timings.items():
        case_attempts = attempts_by_case.get(case_id, [])
        aggregate = _aggregate_attempts(case_attempts)
        case_estimated = any(
            attempt["token_source"] not in {"provider", "unavailable"}
            and attempt["input_tokens"] is not None
            and attempt["output_tokens"] is not None
            for attempt in case_attempts
        )
        case_cost_completeness = (
            "incomplete" if aggregate["unknown_billing_attempts"] else "estimated" if case_estimated else "exact"
        )
        gate_reasons = _timing_gate_reasons(timing)
        critical_coverage_issue_count = timing.get("critical_coverage_issue_count", 0)
        try:
            critical_coverage_issue_count = max(0, int(critical_coverage_issue_count or 0))
        except (TypeError, ValueError):
            critical_coverage_issue_count = 1
        aggregate.update(
            {
                "status": str(timing.get("status", "unknown")),
                "output_kind": timing.get("output_kind"),
                "generated_soap": timing.get("generated_soap"),
                "critical_coverage_issue_count": critical_coverage_issue_count,
                "end_to_end_latency_ms": _rounded(float(timing["end_to_end_latency_ms"])),
                "latency_gate_eligible": not gate_reasons,
                "latency_gate_reasons": gate_reasons,
                "cost_completeness": case_cost_completeness,
                "cost_usd": aggregate["known_cost_usd"] if case_cost_completeness != "incomplete" else None,
                "phase_wall_latency_ms": {
                    name: _rounded(value) for name, value in sorted(phases_by_case.get(case_id, {}).items())
                },
            }
        )
        cases[case_id] = aggregate
        case_costs.append(aggregate["known_cost_usd"])
        e2e_latencies.append(float(timing["end_to_end_latency_ms"]))
        if gate_reasons:
            latency_gate_ineligible[case_id] = gate_reasons
        else:
            eligible_e2e_latencies.append(float(timing["end_to_end_latency_ms"]))

    grouped_stage: dict[str, list[dict[str, Any]]] = defaultdict(list)
    grouped_purpose: dict[str, list[dict[str, Any]]] = defaultdict(list)
    grouped_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for attempt in attempts:
        grouped_stage[attempt["stage"]].append(attempt)
        grouped_purpose[attempt["purpose"]].append(attempt)
        grouped_model[f"{attempt['provider']}/{attempt['requested_model']}"].append(attempt)

    unknown_attempts = sum(attempt["cost_usd"] is None for attempt in attempts)
    estimated_tokens = any(
        attempt["token_source"] not in {"provider", "unavailable"}
        and attempt["input_tokens"] is not None
        and attempt["output_tokens"] is not None
        for attempt in attempts
    )
    cost_completeness = "incomplete" if unknown_attempts else "estimated" if estimated_tokens else "exact"
    known_cost = _rounded(sum(attempt["cost_usd"] or 0.0 for attempt in attempts))
    generated_cases = sum(timing.get("output_kind") in {"final", "safe_partial"} for timing in timing_records)
    selected_cases = len(timing_records)
    total_cost = known_cost if cost_completeness != "incomplete" else None
    eligible_latency_distribution = _distribution(eligible_e2e_latencies)
    latency_gate_p95 = eligible_latency_distribution["p95"]
    latency_gate_coverage_complete = len(eligible_e2e_latencies) == selected_cases
    latency_gate_p95_passed = latency_gate_p95 is not None and latency_gate_p95 < LATENCY_GATE_THRESHOLD_MS
    latency_gate = {
        "threshold_ms": LATENCY_GATE_THRESHOLD_MS,
        "comparison": "strictly_less_than",
        "required_cases": selected_cases,
        "eligible_final_cases": len(eligible_e2e_latencies),
        "coverage_complete": latency_gate_coverage_complete,
        "ineligible_case_ids": sorted(latency_gate_ineligible),
        "ineligible_reasons": {
            case_id: latency_gate_ineligible[case_id] for case_id in sorted(latency_gate_ineligible)
        },
        "eligible_end_to_end_latency_ms": eligible_latency_distribution,
        "eligible_under_threshold_cases": sum(value < LATENCY_GATE_THRESHOLD_MS for value in eligible_e2e_latencies),
        "eligible_under_threshold_rate": (
            _rounded(
                sum(value < LATENCY_GATE_THRESHOLD_MS for value in eligible_e2e_latencies) / len(eligible_e2e_latencies)
            )
            if eligible_e2e_latencies
            else None
        ),
        "p95_under_threshold": latency_gate_p95_passed,
        "passed": bool(selected_cases and latency_gate_coverage_complete and latency_gate_p95_passed),
    }
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "benchmark_id": "aci-bench-vi-soap-performance",
        "pricing": {
            "schema_version": pricing.get("schema_version"),
            "pricing_version": pricing.get("pricing_version"),
            "currency": pricing.get("currency"),
            "models": pricing.get("models"),
        },
        "case_ids": sorted(timings),
        "attempts": attempts,
        "cases": cases,
        "by_stage": {name: _aggregate_attempts(values) for name, values in sorted(grouped_stage.items())},
        "by_purpose": {name: _aggregate_attempts(values) for name, values in sorted(grouped_purpose.items())},
        "by_model": {name: _aggregate_attempts(values) for name, values in sorted(grouped_model.items())},
        "by_phase": {name: _distribution(values) for name, values in sorted(phase_latencies.items())},
        "overall": {
            **_aggregate_attempts(attempts),
            "selected_cases": selected_cases,
            "generated_soap_cases": generated_cases,
            "success_cases": sum(timing.get("status") == "success" for timing in timing_records),
            "safe_partial_cases": sum(timing.get("output_kind") == "safe_partial" for timing in timing_records),
            "failure_cases": sum(timing.get("status") != "success" for timing in timing_records),
            "cost_completeness": cost_completeness,
            "total_cost_usd": total_cost,
            "cost_per_case_usd": _distribution(case_costs) if cost_completeness != "incomplete" else None,
            "cost_per_generated_soap_usd": (
                _rounded(total_cost / generated_cases) if total_cost is not None and generated_cases else None
            ),
            "cost_per_selected_case_usd": (
                _rounded(total_cost / selected_cases) if total_cost is not None and selected_cases else None
            ),
            "end_to_end_latency_ms": _distribution(e2e_latencies),
            "under_30_seconds_cases": sum(value < 30_000 for value in e2e_latencies),
            "under_30_seconds_rate": _rounded(sum(value < 30_000 for value in e2e_latencies) / selected_cases)
            if selected_cases
            else None,
            "total_wall_time_ms": _rounded(sum(e2e_latencies)),
            "latency_gate": latency_gate,
        },
        "validation_errors": list(dict.fromkeys(validation_errors)),
    }
    report["baseline_comparison"] = _baseline_comparison(report, baseline)
    return report


def run(
    *,
    usage: str | Path,
    timings: str | Path,
    pricing: str | Path,
    output: str | Path,
    baseline: str | Path | None = None,
    phases: str | Path | None = None,
) -> dict[str, Any]:
    pricing_payload = load_pricing(pricing)
    report = evaluate(
        _load_jsonl(usage),
        _load_timings(timings),
        pricing_payload,
        baseline=baseline,
        phase_records=_load_jsonl(phases) if phases is not None else (),
    )
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate SOAP benchmark LLM cost and latency.")
    parser.add_argument("--usage", type=Path, required=True)
    parser.add_argument("--timings", type=Path, required=True)
    parser.add_argument("--pricing", type=Path, default=Path("config/llm_pricing.yaml"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--phases", type=Path)
    args = parser.parse_args(argv)
    try:
        report = run(
            usage=args.usage,
            timings=args.timings,
            pricing=args.pricing,
            output=args.output,
            baseline=args.baseline,
            phases=args.phases,
        )
    except (OSError, ValueError, json.JSONDecodeError, yaml.YAMLError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({"status": "ok", "output": str(args.output), "overall": report["overall"]}, ensure_ascii=False))
    return 2 if report["validation_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
