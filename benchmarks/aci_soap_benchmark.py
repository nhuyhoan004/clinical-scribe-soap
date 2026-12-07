"""Generate SOAP-only predictions and run-local usage/timing artifacts for ACI-Bench VI."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from time import perf_counter
from typing import Any

from benchmarks.metrics.evaluate_all import COVERAGE_ISSUE_TYPES
from benchmarks.metrics.evaluate_all import run as run_quality_evaluation
from benchmarks.metrics.fact_gold import run as run_fact_gold_evaluation
from benchmarks.metrics.performance import run as run_performance_evaluation
from src.config import get_settings
from src.extraction.event_models import ClinicalEvent, ClinicalEventsOutput
from src.extraction.extractor import ClinicalEventExtractor
from src.guardrails.policy import AIPurposePolicy
from src.llm.config_file import load_llm_config
from src.llm.gateway import LLMGateway
from src.llm.prompts import get_prompt
from src.llm.request import make_safety_identifier
from src.llm.usage import DailyUsageLogger, PhaseTimingLogger, bind_usage_context
from src.soap.composer import HybridSOAPComposer, SOAPComposer
from src.soap.models import SOAPOutput, SOAPRenderContext
from src.workflow.graph import build_clinical_note_graph
from src.workflow.run_file import get_workflow_timeout_seconds, to_jsonable
from src.workflow.state import initialize_workflow_state, validate_workflow_result

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEST_DATA = REPOSITORY_ROOT / "benchmarks" / "SOAP-Benchmark-VN" / "aci-benchmark-vi"
DEFAULT_CANARY_SEED = 184
DEFAULT_FACT_GOLD = REPOSITORY_ROOT / "benchmarks" / "SOAP-Benchmark-VN" / "fact-gold-vi-transcript"
DEFAULT_BENCHMARK_MANIFEST = REPOSITORY_ROOT / "benchmarks" / "manifests" / "aci_benchmark_112_v1.json"
DEFAULT_OUTPUT_ROOT = REPOSITORY_ROOT / "benchmarks" / "outputs"
DEFAULT_PRICING = REPOSITORY_ROOT / "config" / "llm_pricing.yaml"
DEFAULT_OUTPUT_PREFIX = "benchmark_soap"
SOAP_SECTIONS = ("subjective", "objective", "assessment", "plan")
OUTPUT_PATTERN = re.compile(rf"^{re.escape(DEFAULT_OUTPUT_PREFIX)}_(?P<number>\d+)$")
SPEAKER_TAG = re.compile(r"^\[(?P<speaker>doctor|patient|patient_guest)\]\s*", re.I | re.M)
BENCHMARK_VARIANTS = {
    "A0": {
        "concurrency": 2,
        "recovery": "blocking",
        "soap": "hybrid",
        "latency_budget_seconds": None,
    },
    "A1": {
        "concurrency": 8,
        "recovery": "blocking",
        "soap": "hybrid",
        "latency_budget_seconds": None,
    },
    "A2": {
        "concurrency": 8,
        "recovery": "high_risk",
        "soap": "deterministic",
        "latency_budget_seconds": None,
    },
    "A3": {
        "concurrency": 8,
        "recovery": "high_risk",
        "soap": "deterministic",
        "latency_budget_seconds": 27.0,
    },
    "A4": {
        "concurrency": 8,
        "recovery": "disabled",
        "soap": "deterministic",
        "latency_budget_seconds": 27.0,
    },
    # Same bounded extraction path as A3, with the grounded hybrid renderer.
    # This isolates the quality/latency effect of SOAP rendering in paired runs.
    "A5": {
        "concurrency": 8,
        "recovery": "high_risk",
        "soap": "hybrid",
        "latency_budget_seconds": 27.0,
    },
    # Quality-oriented path with deterministic cue-based blocking recovery and
    # grounded narrative rendering.
    "A6": {
        "concurrency": 8,
        "recovery": "blocking",
        "soap": "hybrid",
        "latency_budget_seconds": None,
    },
}


def load_benchmark_cases(input_directory: str | Path = DEFAULT_TEST_DATA) -> list[dict[str, Any]]:
    directory = Path(input_directory)
    if not directory.is_dir():
        raise ValueError(f"Benchmark input directory does not exist: {directory}")
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        case_id = payload.get("case_id") if isinstance(payload, dict) else None
        transcript = payload.get("transcript") if isinstance(payload, dict) else None
        transcript_text = transcript.get("text") if isinstance(transcript, dict) else None
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"Benchmark case is missing case_id: {path}")
        if case_id in seen:
            raise ValueError(f"Duplicate benchmark case_id: {case_id}")
        if not isinstance(transcript_text, str) or not transcript_text.strip():
            raise ValueError(f"Benchmark case {case_id} has an empty transcript")
        seen.add(case_id)
        cases.append(payload)
    if not cases:
        raise ValueError(f"No benchmark JSON cases found in: {directory}")
    return cases


def load_manifest_cases(
    manifest_path: str | Path,
    *,
    input_directory: str | Path,
) -> tuple[list[dict[str, Any]], dict[str, Any], Path]:
    """Load the exact suite declared by the manifest and verify its source/gold hashes."""

    path = Path(manifest_path)
    if not path.is_file():
        raise ValueError(f"Benchmark manifest does not exist: {path}")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    entries = manifest.get("cases")
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"Benchmark manifest has no cases: {path}")
    if manifest.get("case_count") != len(entries):
        raise ValueError(f"Benchmark manifest case_count is stale: {path}")

    source_dir = Path(str(manifest.get("source_directory") or ""))
    if not source_dir.is_absolute():
        source_dir = REPOSITORY_ROOT / source_dir
    requested_input = Path(input_directory)
    if requested_input.resolve() != source_dir.resolve():
        raise ValueError(
            f"--input does not match manifest source_directory: {requested_input} != {source_dir}"
        )

    gold_dir = Path(str(manifest.get("fact_gold_directory") or ""))
    if not gold_dir.is_absolute():
        gold_dir = REPOSITORY_ROOT / gold_dir
    if not gold_dir.is_dir():
        raise ValueError(f"Manifest fact-gold directory does not exist: {gold_dir}")

    loaded = {str(case["case_id"]): case for case in load_benchmark_cases(source_dir)}
    ordered: list[dict[str, Any]] = []
    manifest_ids: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid case entry in benchmark manifest: {path}")
        case_id = str(entry.get("case_id") or "")
        if not case_id or case_id in manifest_ids:
            raise ValueError(f"Invalid or duplicate manifest case_id: {case_id!r}")
        manifest_ids.add(case_id)
        case = loaded.get(case_id)
        if case is None:
            raise ValueError(f"Manifest source case is missing: {case_id}")
        source_file = source_dir / str(entry.get("source_file") or "")
        gold_file = gold_dir / str(entry.get("gold_file") or "")
        if not source_file.is_file() or _sha256_file(source_file) != entry.get("source_sha256"):
            raise ValueError(f"Manifest source checksum mismatch: {case_id}")
        if not gold_file.is_file() or _sha256_file(gold_file) != entry.get("gold_sha256"):
            raise ValueError(f"Manifest gold checksum mismatch: {case_id}")
        ordered.append(case)
    if set(loaded) != manifest_ids:
        raise ValueError("Benchmark source directory and manifest case IDs do not align")
    return ordered, manifest, gold_dir


def select_stratified_cases(
    cases: Sequence[dict[str, Any]],
    sample_size: int,
    *,
    seed: int = 184,
) -> list[dict[str, Any]]:
    """Select a deterministic, split-balanced canary instead of the first N files."""

    if sample_size <= 0:
        raise ValueError("--sample-size must be greater than zero")
    if sample_size >= len(cases):
        return list(cases)

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        groups[str(case.get("split") or "unknown")].append(case)
    ranked = {
        split: sorted(
            group,
            key=lambda case: hashlib.sha256(f"{seed}:{case['case_id']}".encode()).hexdigest(),
        )
        for split, group in groups.items()
    }
    selected_ids: set[str] = set()
    while len(selected_ids) < sample_size:
        made_progress = False
        for split in sorted(ranked):
            if not ranked[split] or len(selected_ids) == sample_size:
                continue
            selected_ids.add(str(ranked[split].pop(0)["case_id"]))
            made_progress = True
        if not made_progress:
            break
    return [case for case in cases if str(case["case_id"]) in selected_ids]


def adapt_benchmark_transcript(transcript: str) -> str:
    def replacement(match: re.Match[str]) -> str:
        speaker = match.group("speaker").casefold()
        if speaker == "doctor":
            return "Bác sĩ: "
        if speaker == "patient_guest":
            return "Bệnh nhân: [Người nhà] "
        return "Bệnh nhân: "

    return SPEAKER_TAG.sub(replacement, transcript).strip()


def soap_context_for_case(case: dict[str, Any]) -> SOAPRenderContext:
    patient = case.get("patient") if isinstance(case.get("patient"), dict) else {}
    age = patient.get("age")
    if isinstance(age, (int, float)) and not isinstance(age, bool):
        age_bucket = "pediatric" if age < 18 else "older_adult" if age >= 65 else "adult"
    else:
        age_bucket = "unknown"
    gender = str(patient.get("sex", "unknown")).casefold()
    if gender not in {"male", "female", "other"}:
        gender = "unknown"
    return SOAPRenderContext(age_bucket=age_bucket, gender=gender, exclude_case_id=str(case["case_id"]))


def _ensure_terminal_punctuation(text: str) -> str:
    value = text.strip()
    return value if not value or value.endswith((".", "?", "!")) else f"{value}."


def _chief_complaint_index(items: Sequence[Any], clinical_events: ClinicalEventsOutput | None) -> int:
    if clinical_events is None:
        return 0
    event_by_id = {event.event_id: event for event in clinical_events.events}
    non_complaints = {"có", "không", "chưa", "ừm", "hmmm", "được rồi"}
    for index, item in enumerate(items):
        if item.text.strip().casefold().rstrip(".!?") in non_complaints:
            continue
        events = [event_by_id[fact_id] for fact_id in item.fact_ids if fact_id in event_by_id]
        if any(
            event.event_type == "symptom"
            and event.polarity in {"affirmed", "uncertain"}
            and event.temporal_status == "active"
            for event in events
        ):
            return index
    return 0


def _format_fallback_subjective(soap_output: SOAPOutput, clinical_events: ClinicalEventsOutput | None) -> str:
    items = [item for item in soap_output.subjective if item.text.strip()]
    if not items:
        return ""
    chief_index = _chief_complaint_index(items, clinical_events)
    blocks = ["LÝ DO KHÁM", _ensure_terminal_punctuation(items[chief_index].text)]
    history = [_ensure_terminal_punctuation(item.text) for index, item in enumerate(items) if index != chief_index]
    if history:
        blocks.extend(["BỆNH SỬ", "\n".join(history)])
    return "\n\n".join(blocks)


def _format_fallback_assessment(soap_output: SOAPOutput) -> str:
    texts = [_ensure_terminal_punctuation(item.text) for item in soap_output.assessment if item.text.strip()]
    if len(texts) <= 1:
        return "".join(texts)
    return "\n".join(f"{index}. {text}" for index, text in enumerate(texts, 1))


def _plan_label(events: Sequence[ClinicalEvent], text: str) -> str | None:
    if any(event.event_type == "investigation" for event in events):
        return "Xét nghiệm/Kiểm tra bổ sung"
    if any(event.event_type == "medication" for event in events):
        return "Điều trị"
    if any(event.event_type == "care_action" for event in events):
        has_followup = any(qualifier.type == "followup_interval" for event in events for qualifier in event.qualifiers)
        if has_followup or any(cue in text.casefold() for cue in ("tái khám", "gặp lại", "theo dõi", "gọi lại")):
            return "Theo dõi"
        return "Điều trị"
    return None


def _format_fallback_plan(soap_output: SOAPOutput, clinical_events: ClinicalEventsOutput | None) -> str:
    items = [item for item in soap_output.plan if item.text.strip()]
    if not items:
        return ""
    if clinical_events is None:
        return "\n".join(f"• {_ensure_terminal_punctuation(item.text)}" for item in items)
    event_by_id = {event.event_id: event for event in clinical_events.events}
    lines: list[str] = []
    for item in items:
        events = [event_by_id[fact_id] for fact_id in item.fact_ids if fact_id in event_by_id]
        label = _plan_label(events, item.text)
        text = _ensure_terminal_punctuation(item.text.strip().rstrip(".; "))
        lines.append(f"• {label}: {text}" if label else f"• {text}")
    return "\n".join(lines)


def prediction_from_soap(
    case_id: str,
    soap_output: SOAPOutput | None,
    clinical_events: ClinicalEventsOutput | None = None,
) -> dict[str, Any]:
    sections = {
        section: "\n".join(item.text for item in getattr(soap_output, section)) if soap_output else ""
        for section in SOAP_SECTIONS
    }
    if soap_output and soap_output.generation_mode != "llm_rendered":
        sections["subjective"] = _format_fallback_subjective(soap_output, clinical_events)
        sections["assessment"] = _format_fallback_assessment(soap_output)
        sections["plan"] = _format_fallback_plan(soap_output, clinical_events)
    return {
        "case_id": case_id,
        "soap": sections,
        "workflow": {
            "generation_mode": soap_output.generation_mode if soap_output else None,
            "template_id": soap_output.template_id if soap_output else None,
            "few_shot_example_ids": soap_output.few_shot_example_ids if soap_output else [],
            "retrieval_mode": soap_output.retrieval_mode if soap_output else "not_run",
            "render_warnings": soap_output.render_warnings if soap_output else [],
        },
    }


def _extraction_issue_summary(clinical_events: ClinicalEventsOutput | None) -> dict[str, Any]:
    issues = clinical_events.issues if clinical_events is not None else []
    critical = [issue for issue in issues if issue.severity == "critical"]
    critical_coverage = [issue for issue in critical if issue.issue_type in COVERAGE_ISSUE_TYPES]
    return {
        "critical_extraction_issue_count": len(critical),
        "critical_extraction_issue_types": sorted({issue.issue_type for issue in critical}),
        "critical_coverage_issue_count": len(critical_coverage),
        "critical_coverage_issue_types": sorted({issue.issue_type for issue in critical_coverage}),
    }


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, records: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records), encoding="utf-8")


def allocate_benchmark_output_directory(output_root: str | Path = DEFAULT_OUTPUT_ROOT) -> Path:
    """Atomically reserve the next ``benchmark_soap_<n>`` output directory."""

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    existing = [
        int(match.group("number"))
        for path in root.iterdir()
        if path.is_dir() and (match := OUTPUT_PATTERN.fullmatch(path.name))
    ]
    number = max(existing, default=0) + 1
    while True:
        candidate = root / f"{DEFAULT_OUTPUT_PREFIX}_{number}"
        try:
            candidate.mkdir(exist_ok=False)
        except FileExistsError:
            number += 1
            continue
        return candidate


def _sha256_file(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _golden_hash(input_directory: Path, cases: Sequence[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for case in cases:
        path = input_directory / f"{case['case_id']}.json"
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _variant_settings(variant: str, llm_config: dict[str, Any]) -> dict[str, Any]:
    if variant == "configured":
        return {
            "concurrency": int(llm_config.get("extraction_max_concurrency", 2)),
            "batch_turn_limit": int(llm_config.get("extraction_batch_turn_limit", 12)),
            "recovery": str(llm_config.get("extraction_recovery_mode", "blocking")),
            "soap": str(llm_config.get("soap_composer_mode", "hybrid")),
            "latency_budget_seconds": llm_config.get("extraction_latency_budget_seconds"),
        }
    try:
        return {
            **BENCHMARK_VARIANTS[variant],
            "batch_turn_limit": int(llm_config.get("extraction_batch_turn_limit", 12)),
        }
    except KeyError as error:
        raise ValueError(f"Unknown benchmark variant: {variant}") from error


def _build_instrumented_graph(
    usage_logger: DailyUsageLogger,
    phase_logger: PhaseTimingLogger,
    *,
    variant: str,
):
    settings = get_settings()
    llm_config = load_llm_config(settings.llm_config_path)
    variant_config = _variant_settings(variant, llm_config)
    extraction_gateway = LLMGateway(usage_logger=usage_logger)
    soap_gateway = LLMGateway(usage_logger=usage_logger)
    guardrail_gateway = LLMGateway(
        retries=0,
        timeout_seconds=settings.guardrail_timeout_seconds,
        allow_fallback_provider=False,
        usage_logger=usage_logger,
    )
    event_extractor = ClinicalEventExtractor(
        gateway=extraction_gateway,
        batch_turn_limit=variant_config["batch_turn_limit"],
        max_concurrency=variant_config["concurrency"],
        recovery_mode=variant_config["recovery"],
        latency_budget_seconds=variant_config["latency_budget_seconds"],
        phase_observer=phase_logger.log,
    )
    if variant_config["soap"] not in {"deterministic", "hybrid"}:
        raise ValueError("Benchmark SOAP mode must be deterministic or hybrid")
    soap_composer = (
        SOAPComposer() if variant_config["soap"] == "deterministic" else HybridSOAPComposer(gateway=soap_gateway)
    )
    return build_clinical_note_graph(
        event_extractor=event_extractor,
        soap_composer=soap_composer,
        purpose_policy=AIPurposePolicy(guardrail_gateway),
        include_icd=False,
        review_mode="draft_first",
        phase_observer=phase_logger.log,
    )


def _build_gate_report(
    *,
    run_id: str,
    selected_cases: int,
    available_cases: int,
    exception_cases: int,
    quality_report: dict[str, Any] | None,
    fact_gold_report: dict[str, Any] | None,
    performance_report: dict[str, Any] | None,
) -> dict[str, Any]:
    evaluation_available = quality_report is not None and performance_report is not None
    checks: dict[str, dict[str, Any]] = {
        "full_benchmark_scope": {
            "passed": selected_cases == available_cases,
            "observed": selected_cases,
            "required": available_cases,
        },
        "no_exceptions": {
            "passed": exception_cases == 0,
            "observed": exception_cases,
            "required": 0,
        },
        "evaluation_available": {
            "passed": evaluation_available,
            "observed": evaluation_available,
            "required": True,
        },
    }
    if evaluation_available:
        alignment = quality_report["alignment"]
        prediction_gate = quality_report["gates"]["full_prediction_coverage"]
        latency_gate = performance_report["overall"]["latency_gate"]
        checks.update(
            {
                "no_error_predictions": {
                    "passed": not alignment["error_case_ids"],
                    "case_ids": alignment["error_case_ids"],
                    "required_count": 0,
                },
                "no_empty_placeholders": {
                    "passed": not alignment["empty_placeholder_case_ids"],
                    "case_ids": alignment["empty_placeholder_case_ids"],
                    "required_count": 0,
                },
                "no_safe_partials": {
                    "passed": not alignment["safe_partial_case_ids"],
                    "case_ids": alignment["safe_partial_case_ids"],
                    "required_count": 0,
                },
                "no_critical_coverage_issues": {
                    "passed": not alignment["critical_coverage_case_ids"],
                    "case_ids": alignment["critical_coverage_case_ids"],
                    "required_count": 0,
                },
                "full_final_prediction_coverage": {
                    "passed": prediction_gate["passed"],
                    "observed": prediction_gate["eligible_final_prediction_cases"],
                    "required": prediction_gate["required_cases"],
                    "ineligible_reasons": prediction_gate["ineligible_reasons"],
                },
                "latency_sample_integrity": {
                    "passed": latency_gate["coverage_complete"],
                    "observed": latency_gate["eligible_final_cases"],
                    "required": latency_gate["required_cases"],
                    "ineligible_reasons": latency_gate["ineligible_reasons"],
                },
                "eligible_latency_p95_under_30_seconds": {
                    "passed": latency_gate["p95_under_threshold"],
                    "observed_ms": latency_gate["eligible_end_to_end_latency_ms"]["p95"],
                    "required": "<30000ms",
                },
            }
        )
    if fact_gold_report is not None:
        fact_gate = fact_gold_report["release_gate"]
        fact_checks = fact_gate["checks"]
        checks.update(
            {
                "fact_gold_release_eligible": {
                    "passed": fact_gate["eligible"],
                    "observed": "eligible" if fact_gate["eligible"] else "ineligible",
                    "required": "eligible",
                },
                "fact_gold_transcript_supported_only": fact_checks["all_release_gold_transcript_supported"],
                "fact_gold_clinical_facts_only": fact_checks["clinical_facts_only"],
                "fact_gold_clinical_score": fact_checks["clinical_score"],
                "fact_gold_evidence_aligned_recall": fact_checks["evidence_aligned_recall"],
                "fact_gold_polarity_accuracy": fact_checks["polarity_accuracy"],
                "fact_gold_qualifier_requirement_coverage": fact_checks[
                    "qualifier_requirement_coverage"
                ],
            }
        )
    passed = evaluation_available and all(check["passed"] for check in checks.values())
    return {
        "schema_version": "1.0",
        "benchmark_run_id": run_id,
        "gate_profile": "clinical-scribe-full-soap-latency-transcript-fact-v2",
        "status": "pass" if passed else "fail" if evaluation_available else "not_evaluated",
        "passed": passed,
        "checks": checks,
    }


async def run_benchmark(
    *,
    input_directory: str | Path = DEFAULT_TEST_DATA,
    manifest_path: str | Path = DEFAULT_BENCHMARK_MANIFEST,
    output_directory: str | Path | None = None,
    limit: int | None = None,
    sample_size: int | None = None,
    sample_seed: int = 184,
    case_ids: Sequence[str] = (),
    debug: bool = False,
    graph: Any | None = None,
    graph_factory: Callable[[DailyUsageLogger], Any] | None = None,
    variant: str = "configured",
    evaluate_artifacts: bool = True,
) -> dict[str, Any]:
    input_dir = Path(input_directory)
    manifest_file = Path(manifest_path)
    available_cases, suite_manifest, fact_gold_dir = load_manifest_cases(
        manifest_file,
        input_directory=input_dir,
    )
    cases = available_cases
    if limit is not None and sample_size is not None:
        raise ValueError("Pass either --limit or --sample-size, not both")
    selected = {case_id.strip() for case_id in case_ids if case_id.strip()}
    selection_strategy = "full"
    if selected:
        cases = [case for case in cases if case["case_id"] in selected]
        missing = sorted(selected - {case["case_id"] for case in cases})
        if missing:
            raise ValueError(f"Unknown case_id(s): {', '.join(missing)}")
        selection_strategy = "explicit_case_ids"
    if limit is not None:
        if limit <= 0:
            raise ValueError("--limit must be greater than zero")
        cases = cases[:limit]
        selection_strategy = "sequential_limit"
    if sample_size is not None:
        cases = select_stratified_cases(cases, sample_size, seed=sample_seed)
        selection_strategy = "stratified_sample"
    if not cases:
        raise ValueError("No benchmark cases selected")

    settings = get_settings()
    llm_config_path = Path(settings.llm_config_path)
    if not llm_config_path.is_absolute():
        llm_config_path = REPOSITORY_ROOT / llm_config_path
    llm_config = load_llm_config(llm_config_path)
    prompt = get_prompt("clinical_event_extractor", "v5")

    output_dir = Path(output_directory) if output_directory else allocate_benchmark_output_directory()
    output_dir.mkdir(parents=True, exist_ok=True)
    known_artifacts = (
        "selected_references.jsonl",
        "predictions.jsonl",
        "failures.jsonl",
        "llm_usage.jsonl",
        "phase_timings.jsonl",
        "case_timings.jsonl",
        "metrics.json",
        "fact_metrics.json",
        "performance.json",
        "gate_report.json",
        "extraction_prompt.txt",
        "run_summary.json",
    )
    if any((output_dir / name).exists() for name in known_artifacts):
        raise ValueError(f"Benchmark output directory already contains run artifacts: {output_dir}")
    raw_dir = output_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    selected_references_path = output_dir / "selected_references.jsonl"
    predictions_path = output_dir / "predictions.jsonl"
    failures_path = output_dir / "failures.jsonl"
    timings_path = output_dir / "case_timings.jsonl"
    usage_logger = DailyUsageLogger(output_dir)
    usage_logger.path.touch(exist_ok=True)
    phase_logger = PhaseTimingLogger(output_dir)
    phase_logger.path.touch(exist_ok=True)
    prompt_snapshot_path = output_dir / "extraction_prompt.txt"
    prompt_snapshot_path.write_text(prompt.template, encoding="utf-8")
    if graph is not None and graph_factory is not None:
        raise ValueError("Pass either graph or graph_factory, not both")
    active_graph = graph or (
        graph_factory(usage_logger)
        if graph_factory is not None
        else _build_instrumented_graph(
            usage_logger,
            phase_logger,
            variant=variant,
        )
    )
    run_id = output_dir.name
    timeout_seconds = get_workflow_timeout_seconds()
    predictions: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    timings: list[dict[str, Any]] = []
    _write_jsonl(selected_references_path, cases)

    for index, case in enumerate(cases, 1):
        case_id = str(case["case_id"])
        transcript = adapt_benchmark_transcript(case["transcript"]["text"])
        print(f"[{index}/{len(cases)}] {case_id}", flush=True)
        started = perf_counter()
        timing_status = "success"
        output_kind: str | None = None
        generated_soap = False
        issue_summary = _extraction_issue_summary(None)
        try:
            with bind_usage_context(benchmark_run_id=run_id, case_id=case_id):
                state = await asyncio.wait_for(
                    active_graph.ainvoke(
                        initialize_workflow_state(
                            transcript,
                            workflow_run_id=case_id,
                            safety_identifier=make_safety_identifier(case_id),
                            soap_context=soap_context_for_case(case),
                        )
                    ),
                    timeout=timeout_seconds,
                )
            result = validate_workflow_result(state)
            prediction = prediction_from_soap(case_id, result.soap_output, result.clinical_events)
            generated_soap = any(prediction["soap"][section].strip() for section in SOAP_SECTIONS)
            issue_summary = _extraction_issue_summary(result.clinical_events)
            output_kind = (
                "safe_partial"
                if generated_soap and (result.has_blocking_missing_fields or result.has_blocking_review_items)
                else "final"
                if generated_soap
                else None
            )
            prediction["workflow"].update(
                {
                    "status": result.workflow_status,
                    "extraction_status": result.extraction_status,
                    "output_kind": output_kind,
                    "generated_soap": generated_soap,
                    **issue_summary,
                    "errors": result.errors,
                }
            )
            _write_json(
                raw_dir / f"{case_id}.json",
                {"case_id": case_id, "source_file": str(input_dir / f"{case_id}.json"), "state": to_jsonable(result)},
            )
        except Exception as error:
            timing_status = "error"
            prediction = prediction_from_soap(case_id, None)
            prediction["workflow"].update(
                {
                    "status": "error",
                    "extraction_status": "failed",
                    "output_kind": None,
                    "generated_soap": False,
                    **issue_summary,
                    "errors": [f"{type(error).__name__}: {error}"],
                }
            )
            failure = {"case_id": case_id, "error_type": type(error).__name__, "error": str(error)}
            failures.append(failure)
            _write_json(raw_dir / f"{case_id}.json", failure)
            print(f"  error: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
        timings.append(
            {
                "case_id": case_id,
                "status": timing_status,
                "output_kind": output_kind,
                "generated_soap": generated_soap,
                "critical_coverage_issue_count": issue_summary["critical_coverage_issue_count"],
                "end_to_end_latency_ms": round((perf_counter() - started) * 1000, 3),
            }
        )
        predictions.append(prediction)
        _write_jsonl(predictions_path, predictions)
        _write_jsonl(failures_path, failures)
        _write_jsonl(timings_path, timings)
        if debug:
            print(json.dumps(prediction, ensure_ascii=False, indent=2), flush=True)

    metrics_path = output_dir / "metrics.json"
    fact_metrics_path = output_dir / "fact_metrics.json"
    performance_path = output_dir / "performance.json"
    quality_report: dict[str, Any] | None = None
    fact_gold_report: dict[str, Any] | None = None
    performance_report: dict[str, Any] | None = None
    if evaluate_artifacts:
        # Always evaluate against the exact selected manifest so coverage and
        # structure describe the selected run rather than the full corpus.
        quality_report = run_quality_evaluation(
            references=selected_references_path,
            predictions=predictions_path,
            output=metrics_path,
            include_cases=True,
        )
        fact_gold_report = run_fact_gold_evaluation(
            gold=fact_gold_dir,
            predictions=raw_dir,
            output=fact_metrics_path,
            case_ids=[str(case["case_id"]) for case in cases],
            include_cases=True,
            # Preserve a diagnostic report even when workflow exceptions leave
            # some raw cases without clinical_events; the release gate already
            # fails those cases separately.
            require_full_coverage=False,
        )
        performance_report = run_performance_evaluation(
            usage=usage_logger.path,
            timings=timings_path,
            phases=phase_logger.path,
            pricing=DEFAULT_PRICING,
            output=performance_path,
        )

    quality_summary = None
    if quality_report is not None:
        quality_summary = {
            "alignment": quality_report["alignment"],
            "gates": quality_report["gates"],
            "structure": quality_report["summary"]["overall"]["soap.structure"],
        }
    gate_report_path = output_dir / "gate_report.json"
    gate_report = _build_gate_report(
        run_id=run_id,
        selected_cases=len(cases),
        available_cases=len(available_cases),
        exception_cases=len(failures),
        quality_report=quality_report,
        fact_gold_report=fact_gold_report,
        performance_report=performance_report,
    )
    _write_json(gate_report_path, gate_report)
    alignment = quality_report["alignment"] if quality_report is not None else None
    summary = {
        "schema_version": "2.0",
        "benchmark_run_id": run_id,
        "input_directory": str(input_dir),
        "output_directory": str(output_dir),
        "run_kind": "full" if len(cases) == len(available_cases) else "partial",
        "available_cases": len(available_cases),
        "selected_cases": len(cases),
        "total_cases": len(cases),
        "case_ids": [str(case["case_id"]) for case in cases],
        "selection_strategy": selection_strategy,
        "sample_seed": sample_seed if selection_strategy == "stratified_sample" else None,
        "predicted_soap_cases": sum(
            any(prediction["soap"][section].strip() for section in SOAP_SECTIONS) for prediction in predictions
        ),
        "exception_cases": len(failures),
        "empty_placeholder_cases": len(alignment["empty_placeholder_case_ids"]) if alignment else None,
        "safe_partial_cases": len(alignment["safe_partial_case_ids"]) if alignment else None,
        "critical_coverage_cases": len(alignment["critical_coverage_case_ids"]) if alignment else None,
        "eligible_final_prediction_cases": alignment["eligible_final_prediction_cases"] if alignment else None,
        "provider": llm_config.get("provider") or settings.llm_provider,
        "model": llm_config.get("model") or settings.llm_model or settings.model_name,
        "llm_config_sha256": _sha256_file(llm_config_path),
        "pricing_sha256": _sha256_file(DEFAULT_PRICING),
        "golden_manifest_sha256": _golden_hash(input_dir, cases),
        "suite_manifest": str(manifest_file.resolve()),
        "suite_manifest_sha256": _sha256_file(manifest_file),
        "suite_sha256": suite_manifest.get("suite_sha256"),
        "fact_gold_directory": str(fact_gold_dir),
        "fact_gold_manifest_sha256": _sha256_file(fact_gold_dir / "manifest.json"),
        "include_icd": False,
        "benchmark_variant": variant,
        "extraction_prompt_version": "v5",
        "extraction_prompt_sha256": _sha256_file(prompt_snapshot_path),
        "extraction_prompt_snapshot": str(prompt_snapshot_path),
        "variant_settings": _variant_settings(variant, llm_config),
        "evaluation_enabled": evaluate_artifacts,
        "quality_summary": quality_summary,
        "fact_gold_summary": fact_gold_report["summary"]["overall"] if fact_gold_report else None,
        "fact_gold_release_gate": fact_gold_report["release_gate"] if fact_gold_report else None,
        "performance_summary": performance_report["overall"] if performance_report else None,
        "gate_summary": {
            "status": gate_report["status"],
            "passed": gate_report["passed"],
            "checks": gate_report["checks"],
        },
        "selected_references": str(selected_references_path),
        "predictions": str(predictions_path),
        "failures": str(failures_path),
        "raw": str(raw_dir),
        "usage": str(usage_logger.path),
        "phase_timings": str(phase_logger.path),
        "timings": str(timings_path),
        "metrics": str(metrics_path) if evaluate_artifacts else None,
        "fact_metrics": str(fact_metrics_path) if evaluate_artifacts else None,
        "performance": str(performance_path) if evaluate_artifacts else None,
        "gate_report": str(gate_report_path),
        "run_summary": str(output_dir / "run_summary.json"),
    }
    _write_json(output_dir / "run_summary.json", summary)
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate ACI-Bench VI SOAP-only predictions and usage artifacts.")
    parser.add_argument("--input", type=Path, default=DEFAULT_TEST_DATA)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_BENCHMARK_MANIFEST)
    parser.add_argument(
        "--output",
        type=Path,
        help="Custom output directory. Omit this option to reserve the next benchmark_soap_<n> directory.",
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--sample-size",
        type=int,
        help="Select a deterministic canary balanced across source splits.",
    )
    parser.add_argument("--sample-seed", type=int, default=DEFAULT_CANARY_SEED)
    parser.add_argument(
        "--all-cases",
        action="store_true",
        help="Run all 112 cases (already the default; retained for explicit scripts).",
    )
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--variant", choices=["configured", *BENCHMARK_VARIANTS], default="configured")
    parser.add_argument(
        "--skip-evaluation",
        action="store_true",
        help="Generate run artifacts without offline quality/performance reports.",
    )
    args = parser.parse_args(argv)
    if args.all_cases and (args.sample_size is not None or args.limit is not None or args.case_id):
        parser.error("--all-cases cannot be combined with --sample-size, --limit or --case-id")
    try:
        output = args.output or allocate_benchmark_output_directory()
        summary = asyncio.run(
            run_benchmark(
                input_directory=args.input,
                manifest_path=args.manifest,
                output_directory=output,
                limit=args.limit,
                sample_size=args.sample_size,
                sample_seed=args.sample_seed,
                case_ids=args.case_id,
                debug=args.debug,
                variant=args.variant,
                evaluate_artifacts=not args.skip_evaluation,
            )
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["exception_cases"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
