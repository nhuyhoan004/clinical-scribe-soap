"""Evaluate SOAP output coverage and section structure.

Clinical quality is evaluated separately against transcript-reviewed structured
fact gold. Text-overlap metrics are intentionally excluded because similarity to
a reference note is not evidence of clinical correctness.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SOAP_SECTIONS = ("subjective", "objective", "assessment", "plan")
SOAP_ALIASES = {
    "subjective": ("subjective", "s"),
    "objective": ("objective", "o"),
    "assessment": ("assessment", "a"),
    "plan": ("plan", "p"),
}
CASE_ID_PATTERN = re.compile(r"D2N\d+-(?:virtassist|virtscribe|aci)", re.IGNORECASE)
WORD_PATTERN = re.compile(r"\d+(?:[.,/]\d+)*|[^\W\d_]+", re.UNICODE)
COVERAGE_ISSUE_TYPES = frozenset(
    {
        "missing_turn_output",
        "uncovered_clinical_clause",
        "recovery_capacity_exceeded",
        "unexpected_context_turn_output",
        "latency_budget_exceeded",
        "llm_error",
        "structured_output_error",
    }
)
METRIC_CATALOG = {
    "profile_id": "clinical-scribe-aci-soap-v5",
    "primary": [
        {
            "name": "prediction_coverage",
            "label": "Eligible final prediction coverage",
            "components": ["coverage", "passed"],
        },
        {
            "name": "section_structure",
            "label": "SOAP Section Structure",
            "components": ["expected_section_recall", "unexpected_section_rate", "all_expected_sections_present"],
        },
    ],
    "secondary": [],
    "diagnostic": [],
}


def _rounded(value: float) -> float:
    return round(float(value), 6)


def _token_count(text: str) -> int:
    return len(WORD_PATTERN.findall(text.casefold()))


def _case_id(record: dict[str, Any]) -> str | None:
    for key in ("case_id", "id", "encounter_id", "file"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _records_from_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    if _case_id(payload):
        return [payload]
    for key in ("cases", "records", "predictions", "data"):
        if isinstance(payload.get(key), list):
            return [item for item in payload[key] if isinstance(item, dict)]
    records: list[dict[str, Any]] = []
    for case_id, value in payload.items():
        if not CASE_ID_PATTERN.fullmatch(str(case_id)):
            continue
        if isinstance(value, dict):
            records.append({"case_id": case_id, **value})
    return records


def load_records(path: str | Path) -> dict[str, dict[str, Any]]:
    source = Path(path)
    if not source.exists():
        raise ValueError(f"Input does not exist: {source}")
    files = [source] if source.is_file() else sorted((*source.glob("*.json"), *source.glob("*.jsonl")))
    records: dict[str, dict[str, Any]] = {}
    for file_path in files:
        if file_path.suffix.casefold() == ".jsonl":
            payloads = [json.loads(line) for line in file_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        else:
            payloads = [json.loads(file_path.read_text(encoding="utf-8"))]
        for payload in payloads:
            for record in _records_from_payload(payload):
                case_id = _case_id(record)
                if case_id is None:
                    continue
                if case_id in records:
                    raise ValueError(f"Duplicate case_id {case_id!r} in {source}")
                records[case_id] = record
    if not records:
        raise ValueError(f"No records with case_id found in: {source}")
    return records


def _containers(record: dict[str, Any]) -> list[dict[str, Any]]:
    containers = [record]
    containers.extend(record[key] for key in ("output", "result", "response") if isinstance(record.get(key), dict))
    return containers


def _workflow_metadata(record: dict[str, Any]) -> dict[str, Any]:
    for container in _containers(record):
        workflow = container.get("workflow")
        if isinstance(workflow, dict):
            return workflow
    return {}


def _prediction_diagnostics(record: dict[str, Any], *, record_present: bool) -> dict[str, Any]:
    """Classify generation health independently from case-ID alignment.

    Plain legacy predictions without workflow metadata remain eligible when they
    contain SOAP text. Explicit benchmark workflow metadata, when present, is
    fail-closed for errors, safe partials, and critical extraction coverage gaps.
    """

    if not record_present:
        return {
            "classification": "missing",
            "nonempty_sections": [],
            "has_nonempty_soap": False,
            "is_generated_soap": False,
            "is_error": False,
            "is_safe_partial": False,
            "has_critical_coverage_issue": False,
            "critical_coverage_issue_count": 0,
            "eligible_final_prediction": False,
            "gate_reasons": ["missing_prediction_record"],
        }

    sections = soap_sections(record) or {}
    nonempty_sections = [section for section in SOAP_SECTIONS if sections.get(section, "").strip()]
    workflow = _workflow_metadata(record)
    workflow_status = str(workflow.get("status") or "").strip().casefold()
    extraction_status = str(workflow.get("extraction_status") or "").strip().casefold()
    raw_output_kind = workflow.get("output_kind")
    output_kind = str(raw_output_kind).strip().casefold() if raw_output_kind is not None else None
    is_error = workflow_status == "error" or extraction_status == "failed" or output_kind == "error"
    is_safe_partial = output_kind == "safe_partial"

    raw_issue_count = workflow.get("critical_coverage_issue_count", 0)
    try:
        critical_issue_count = max(0, int(raw_issue_count or 0))
    except (TypeError, ValueError):
        critical_issue_count = 1
    raw_issue_types = workflow.get("critical_coverage_issue_types", [])
    if not isinstance(raw_issue_types, (list, tuple, set, frozenset)):
        raw_issue_types = [raw_issue_types] if raw_issue_types is not None else []
    critical_issue_types = {str(value).strip().casefold() for value in raw_issue_types if str(value).strip()}
    critical_issue_count = max(
        critical_issue_count,
        sum(issue_type in COVERAGE_ISSUE_TYPES for issue_type in critical_issue_types),
    )
    has_critical_coverage_issue = bool(critical_issue_count or critical_issue_types & COVERAGE_ISSUE_TYPES)
    has_nonempty_soap = bool(nonempty_sections)
    is_generated_soap = has_nonempty_soap and not is_error
    recognized_final_kind = output_kind in {None, "", "final"}

    gate_reasons: list[str] = []
    if is_error:
        gate_reasons.append("workflow_error")
    if not has_nonempty_soap:
        gate_reasons.append("empty_soap_placeholder")
    if is_safe_partial:
        gate_reasons.append("safe_partial")
    if has_critical_coverage_issue:
        gate_reasons.append("critical_coverage_issue")
    if is_generated_soap and not is_safe_partial and not recognized_final_kind:
        gate_reasons.append("unsupported_output_kind")
    eligible = is_generated_soap and recognized_final_kind and not is_safe_partial and not has_critical_coverage_issue

    if is_error:
        classification = "error"
    elif not has_nonempty_soap:
        classification = "empty_placeholder"
    elif is_safe_partial:
        classification = "safe_partial"
    elif has_critical_coverage_issue:
        classification = "critical_coverage"
    elif not recognized_final_kind:
        classification = "unsupported_output_kind"
    else:
        classification = "final"
    return {
        "classification": classification,
        "nonempty_sections": nonempty_sections,
        "has_nonempty_soap": has_nonempty_soap,
        "is_generated_soap": is_generated_soap,
        "is_error": is_error,
        "is_safe_partial": is_safe_partial,
        "has_critical_coverage_issue": has_critical_coverage_issue,
        "critical_coverage_issue_count": critical_issue_count,
        "eligible_final_prediction": eligible,
        "gate_reasons": gate_reasons,
    }


def soap_sections(record: dict[str, Any]) -> dict[str, str] | None:
    for container in _containers(record):
        candidates = [container]
        if isinstance(container.get("soap"), dict):
            candidates.insert(0, container["soap"])
        for candidate in candidates:
            lowered = {str(key).casefold(): value for key, value in candidate.items()}
            found: dict[str, str] = {}
            for section, aliases in SOAP_ALIASES.items():
                value = next((lowered[alias] for alias in aliases if isinstance(lowered.get(alias), str)), None)
                if value is not None:
                    found[section] = value
            if found:
                return found
    return None


def _full_soap(sections: dict[str, str]) -> str:
    return "\n\n".join(sections.get(section, "") for section in SOAP_SECTIONS)


def _aggregate_structure(cases: list[dict[str, Any]]) -> dict[str, Any]:
    expected = sum(case["structure"]["expected_sections"] for case in cases)
    present = sum(case["structure"]["present_expected_sections"] for case in cases)
    optional = sum(case["structure"]["optional_sections"] for case in cases)
    unexpected = sum(case["structure"]["unexpected_sections"] for case in cases)
    correct_abstentions = sum(case["structure"]["correct_abstentions"] for case in cases)
    per_section: dict[str, Any] = {}
    for section in SOAP_SECTIONS:
        required_cases = sum(case["structure"]["per_section"][section]["expected"] for case in cases)
        present_cases = sum(case["structure"]["per_section"][section]["present_expected"] for case in cases)
        optional_cases = len(cases) - required_cases
        unexpected_cases = sum(case["structure"]["per_section"][section]["unexpected"] for case in cases)
        per_section[section] = {
            "expected_cases": required_cases,
            "expected_presence_rate": _rounded(present_cases / required_cases) if required_cases else 1.0,
            "optional_cases": optional_cases,
            "unexpected_section_rate": _rounded(unexpected_cases / optional_cases) if optional_cases else 0.0,
        }
    return {
        "support": len(cases),
        "expected_sections": expected,
        "expected_section_recall": _rounded(present / expected) if expected else 1.0,
        "unexpected_section_rate": _rounded(unexpected / optional) if optional else 0.0,
        "correct_abstention_rate": _rounded(correct_abstentions / optional) if optional else None,
        "all_expected_sections_present": (
            _rounded(sum(case["structure"]["all_expected_sections_present"] for case in cases) / len(cases))
            if cases
            else None
        ),
        "per_section": per_section,
    }


def _aggregate(cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {"soap.structure": _aggregate_structure(cases)}


def _grouped(cases: list[dict[str, Any]], key: str) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        groups[str(case[key])].append(case)
    return {name: _aggregate(values) for name, values in sorted(groups.items())}


def evaluate(
    references: dict[str, dict[str, Any]],
    predictions: dict[str, dict[str, Any]],
    *,
    include_cases: bool = False,
) -> dict[str, Any]:
    targets = [*(f"soap.{section}" for section in SOAP_SECTIONS), "soap.full"]
    cases: list[dict[str, Any]] = []
    missing_case_ids: list[str] = []
    for case_id, reference in references.items():
        reference_sections = soap_sections(reference)
        if reference_sections is None or any(section not in reference_sections for section in SOAP_SECTIONS):
            raise ValueError(f"Reference {case_id} is missing a SOAP section")
        prediction_present = case_id in predictions
        prediction = predictions.get(case_id, {})
        prediction_sections = soap_sections(prediction) or {}
        prediction_diagnostics = _prediction_diagnostics(prediction, record_present=prediction_present)
        if not prediction_present:
            missing_case_ids.append(case_id)
        missing_targets: set[str] = set()
        for target in targets:
            if target == "soap.full":
                expected = _full_soap(reference_sections)
                predicted = _full_soap(prediction_sections) if prediction_sections else ""
            else:
                section = target.removeprefix("soap.")
                expected = reference_sections[section]
                predicted = prediction_sections.get(section, "")
            if expected.strip() and not predicted.strip():
                missing_targets.add(target)
        per_section_structure = {
            section: {
                "expected": bool(reference_sections[section].strip()),
                "present_expected": bool(
                    reference_sections[section].strip() and prediction_sections.get(section, "").strip()
                ),
                "unexpected": bool(
                    not reference_sections[section].strip() and prediction_sections.get(section, "").strip()
                ),
            }
            for section in SOAP_SECTIONS
        }
        expected_sections = sum(item["expected"] for item in per_section_structure.values())
        present_expected_sections = sum(item["present_expected"] for item in per_section_structure.values())
        optional_sections = len(SOAP_SECTIONS) - expected_sections
        unexpected_sections = sum(item["unexpected"] for item in per_section_structure.values())
        transcript = reference.get("transcript", {})
        transcript_text = transcript.get("text", "") if isinstance(transcript, dict) else str(transcript)
        patient = reference.get("patient", {})
        cases.append(
            {
                "case_id": case_id,
                "split": reference.get("split", "unknown"),
                "interaction_mode": reference.get("interaction_mode", "unknown"),
                "source_length": "<=512" if _token_count(transcript_text) <= 512 else ">512",
                "patient_sex": patient.get("sex", "unknown") if isinstance(patient, dict) else "unknown",
                "missing_targets": missing_targets,
                "prediction": prediction_diagnostics,
                "structure": {
                    "expected_sections": expected_sections,
                    "present_expected_sections": present_expected_sections,
                    "optional_sections": optional_sections,
                    "unexpected_sections": unexpected_sections,
                    "correct_abstentions": optional_sections - unexpected_sections,
                    "all_expected_sections_present": present_expected_sections == expected_sections,
                    "per_section": per_section_structure,
                },
            }
        )
    missing_target_counts = {target: sum(target in case["missing_targets"] for case in cases) for target in targets}
    generated_case_ids = [case["case_id"] for case in cases if case["prediction"]["is_generated_soap"]]
    eligible_case_ids = [case["case_id"] for case in cases if case["prediction"]["eligible_final_prediction"]]
    empty_case_ids = [case["case_id"] for case in cases if case["prediction"]["classification"] == "empty_placeholder"]
    error_case_ids = [case["case_id"] for case in cases if case["prediction"]["is_error"]]
    safe_partial_case_ids = [case["case_id"] for case in cases if case["prediction"]["is_safe_partial"]]
    critical_coverage_case_ids = [
        case["case_id"] for case in cases if case["prediction"]["has_critical_coverage_issue"]
    ]
    ineligible_case_ids = [case["case_id"] for case in cases if not case["prediction"]["eligible_final_prediction"]]
    ineligible_reasons = {
        case["case_id"]: case["prediction"]["gate_reasons"]
        for case in cases
        if not case["prediction"]["eligible_final_prediction"]
    }
    eligible_coverage = _rounded(len(eligible_case_ids) / len(references))
    report: dict[str, Any] = {
        "schema_version": "3.0",
        "benchmark_id": "aci-bench-vi",
        "metric_suite": "clinical-scribe-aci-soap-v5",
        "metric_catalog": METRIC_CATALOG,
        "targets": targets,
        "alignment": {
            "reference_cases": len(references),
            "prediction_cases": len(predictions),
            "matched_cases": len(references) - len(missing_case_ids),
            "coverage": _rounded((len(references) - len(missing_case_ids)) / len(references)),
            "missing_case_ids": missing_case_ids,
            "extra_case_ids": sorted(set(predictions) - set(references)),
            "missing_target_counts": missing_target_counts,
            "missing_target_rates": {
                name: _rounded(count / len(cases)) for name, count in missing_target_counts.items()
            },
            "generated_soap_cases": len(generated_case_ids),
            "generated_soap_coverage": _rounded(len(generated_case_ids) / len(references)),
            "eligible_final_prediction_cases": len(eligible_case_ids),
            "eligible_final_prediction_coverage": eligible_coverage,
            "empty_placeholder_case_ids": empty_case_ids,
            "error_case_ids": error_case_ids,
            "safe_partial_case_ids": safe_partial_case_ids,
            "critical_coverage_case_ids": critical_coverage_case_ids,
        },
        "gates": {
            "full_prediction_coverage": {
                "required_cases": len(references),
                "eligible_final_prediction_cases": len(eligible_case_ids),
                "coverage": eligible_coverage,
                "passed": len(eligible_case_ids) == len(references),
                "ineligible_case_ids": ineligible_case_ids,
                "ineligible_reasons": ineligible_reasons,
            }
        },
        "summary": {
            "overall": _aggregate(cases),
            "by_split": _grouped(cases, "split"),
            "by_interaction_mode": _grouped(cases, "interaction_mode"),
            "by_source_length": _grouped(cases, "source_length"),
            "by_patient_sex": _grouped(cases, "patient_sex"),
        },
    }
    if include_cases:
        report["cases"] = [
            {
                "case_id": case["case_id"],
                "missing_targets": sorted(case["missing_targets"]),
                "prediction": case["prediction"],
                "structure": case["structure"],
            }
            for case in cases
        ]
    return report


def run(
    *,
    references: str | Path,
    predictions: str | Path,
    output: str | Path,
    include_cases: bool = True,
) -> dict[str, Any]:
    report = evaluate(
        load_records(references),
        load_records(predictions),
        include_cases=include_cases,
    )
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate SOAP prediction coverage and section structure.")
    parser.add_argument("--references", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--include-cases", action="store_true")
    parser.add_argument(
        "--require-full-coverage",
        action="store_true",
        help=(
            "Exit 1 unless every reference has a non-empty final SOAP prediction "
            "without workflow errors, safe-partial status, or critical coverage issues."
        ),
    )
    args = parser.parse_args(argv)
    try:
        report = run(
            references=args.references,
            predictions=args.predictions,
            output=args.output,
            include_cases=args.include_cases,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    coverage_gate = report["gates"]["full_prediction_coverage"]
    gate_failed = args.require_full_coverage and not coverage_gate["passed"]
    print(
        json.dumps(
            {
                "status": "gate_failed" if gate_failed else "ok",
                "output": str(args.output),
                "alignment": report["alignment"],
                "full_prediction_coverage": coverage_gate,
            },
            ensure_ascii=False,
        )
    )
    return 1 if gate_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
