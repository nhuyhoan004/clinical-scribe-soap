"""CLI for the SOAP LLM-as-judge suite.

The report is written to its own file and never merged into ``metrics.json``,
``run_summary.json`` or the fact-gold report.  Those state that no
model-as-judge participates in them, and that has to stay true: a deterministic
release gate loses its meaning the moment a non-reproducible number is folded
into it.

Task A (hallucination) needs only predictions and transcripts.  Task B
(severity) additionally needs a fact-gold report produced with
``--include-cases``, because it labels mismatches that evaluator already found::

    python -m benchmarks.metrics.fact_gold \\
      --gold benchmarks/SOAP-Benchmark-VN/fact-gold-vi \\
      --predictions benchmarks/outputs/benchmark_soap_1/raw \\
      --output benchmarks/outputs/benchmark_soap_1/fact-metrics.json \\
      --include-cases --allow-partial-coverage

    python -m src.evaluation.runner --task all \\
      --predictions benchmarks/outputs/benchmark_soap_1/raw \\
      --source benchmarks/SOAP-Benchmark-VN/aci-benchmark-vi \\
      --gold benchmarks/SOAP-Benchmark-VN/fact-gold-vi \\
      --fact-metrics benchmarks/outputs/benchmark_soap_1/fact-metrics.json \\
      --judge-model gpt-4o \\
      --output benchmarks/outputs/benchmark_soap_1/llm-judge.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.evaluation.artifacts import build_judge_cases, load_gold, load_predictions, load_transcripts
from src.evaluation.config import (
    DEFAULT_JUDGE_CONFIG_PATH,
    JudgeConfigError,
    apply_overrides,
    load_judge_config,
)
from src.evaluation.judge import SOAPJudge
from src.evaluation.mismatches import collect_mismatches, evaluated_fact_count, load_fact_metrics
from src.evaluation.models import JudgeModel
from src.evaluation.scoring import (
    hallucination_agreement,
    hallucination_metrics,
    severity_agreement,
    severity_metrics,
)

SCHEMA_VERSION = "1.0"
PROFILE_ID = "clinical-scribe-soap-llm-judge-v1"
DEFAULT_OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "outputs"
DEFAULT_OUTPUT_PREFIX = "llm-judge"
DEFAULT_BENCHMARK_DATA = Path(__file__).resolve().parents[2] / "benchmarks" / "SOAP-Benchmark-VN"
DEFAULT_SOURCE = DEFAULT_BENCHMARK_DATA / "aci-benchmark-vi"
DEFAULT_GOLD = DEFAULT_BENCHMARK_DATA / "fact-gold-vi"
_UNSAFE_IN_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
ADVISORY_NOTE = (
    "Advisory diagnostic layer. These rates are produced by an LLM judge and are not reproducible "
    "run to run. They never gate a release and never replace benchmarks.metrics.fact_gold, which "
    "stays the deterministic clinical metric."
)


logger = logging.getLogger("src.evaluation")


def _configure_logging(verbose: bool) -> None:
    """Send progress to stderr so stdout stays a single machine-readable JSON line.

    On by default: a judge run costs money and takes minutes, and the previous
    silent version gave no way to tell a working run from one where every request
    was rejected -- both ended with ``status: ok``.
    """

    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    if logger.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)


def latest_run_dir(output_root: Path = DEFAULT_OUTPUT_ROOT) -> Path | None:
    """Highest-numbered ``benchmark_soap_<n>`` directory that actually holds raw predictions.

    Only used to fill CLI defaults so a bare ``python -m src.evaluation.runner``
    judges the most recent run.  A directory without ``raw/`` is skipped: an
    interrupted benchmark leaves the folder behind but nothing to score.
    """

    if not output_root.is_dir():
        return None
    candidates = [path for path in output_root.glob("benchmark_soap_*") if (path / "raw").is_dir()]
    if not candidates:
        return None

    def _run_number(path: Path) -> int:
        suffix = path.name.rsplit("_", 1)[-1]
        return int(suffix) if suffix.isdigit() else -1

    return max(candidates, key=_run_number)


def _model_slug(model: str) -> str:
    """Fold a model id into a filename fragment.

    OpenRouter ids carry a vendor prefix (``meta-llama/llama-3``), so the slash
    has to go before the name ever reaches the filesystem.
    """

    return _UNSAFE_IN_FILENAME.sub("_", model).strip("_") or "unknown"


def allocate_output_path(judge: JudgeModel, output_root: str | Path = DEFAULT_OUTPUT_ROOT) -> Path:
    """Atomically reserve the next llm-judge_<model>_<n>.json report path.

    Mirrors ``allocate_benchmark_output_path`` in the ICD benchmark: the file is
    created empty at reservation time so two concurrent runs cannot pick the same
    number.  Reservation happens after judging rather than before, so a run that
    fails partway leaves no orphan file behind.

    The model is part of the name because judge reports are only comparable
    within one judge -- two files differing solely by a run number, but scored by
    different models, invite exactly the comparison that is not valid.
    """

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    prefix = f"{DEFAULT_OUTPUT_PREFIX}_{_model_slug(judge.model)}"
    number = 1
    while True:
        candidate = root / f"{prefix}_{number}.json"
        try:
            candidate.touch(exist_ok=False)
        except FileExistsError:
            number += 1
            continue
        return candidate


def _select(mapping: dict[str, Any], case_ids: Sequence[str], limit: int | None) -> dict[str, Any]:
    selected = {key.strip() for key in case_ids if key.strip()}
    if selected:
        missing = sorted(selected - set(mapping))
        if missing:
            raise ValueError("Predictions are unavailable for case IDs: " + ", ".join(missing))
        mapping = {key: value for key, value in mapping.items() if key in selected}
    if limit is not None:
        mapping = dict(sorted(mapping.items())[:limit])
    return mapping


def _log_coverage(task: str, judge: SOAPJudge, records: Sequence[Any]) -> None:
    """Report how much of the task the judge actually answered.

    A run where every request was rejected still produces a full set of records,
    all of them ``missing_response``, and still exits ``status: ok``.  Coverage is
    the number that separates the two, so it is logged rather than left for
    whoever opens the report later.
    """

    judged = sum(1 for record in records if record.status == "judged")
    total = len(records)
    coverage = judged / total if total else 0.0
    message = "%s: %s judged %d/%d (%.1f%%)"
    arguments = (task, judge.judge.model, judged, total, coverage * 100)
    if judged == 0 and total:
        logger.error(message + " -- every request failed, the report carries no metric", *arguments)
    elif coverage < 0.95:
        logger.warning(message + " -- the gap is counted as missing_response", *arguments)
    else:
        logger.info(message, *arguments)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    logger.info("loading predictions from %s", args.predictions)
    predictions = _select(load_predictions(args.predictions), args.case_id, args.limit)
    transcripts = load_transcripts(args.source, case_ids=sorted(predictions))
    cases = build_judge_cases(predictions, transcripts)
    logger.info(
        "loaded %d cases / %d statements from %s",
        len(cases),
        sum(len(case.statements) for case in cases),
        args.source,
    )

    config = apply_overrides(
        load_judge_config(args.config),
        judge_provider=args.judge_provider,
        judge_model=args.judge_model,
        second_judge_provider=args.second_judge_provider,
        second_judge_model=args.second_judge_model,
        max_concurrency=args.max_concurrency,
        no_second_judge=args.no_second_judge,
    )
    judges = [SOAPJudge.from_config(config, config.primary)]
    if config.secondary is not None:
        judges.append(SOAPJudge.from_config(config, config.secondary))
    logger.info(
        "task=%s judges=%s concurrency=%d",
        args.task,
        ", ".join(f"{judge.judge.provider}:{judge.judge.model}" for judge in judges),
        config.max_concurrency,
    )

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "profile_id": PROFILE_ID,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "advisory": ADVISORY_NOTE,
        "config": config.as_dict(),
        "scope": {
            "cases": len(cases),
            "case_ids": [case.case_id for case in cases],
            "statements": sum(len(case.statements) for case in cases),
        },
    }

    if args.task in {"hallucination", "all"}:
        runs = []
        for judge in judges:
            logger.info("task A (hallucination): judging %d cases with %s", len(cases), judge.judge.model)
            runs.append(await judge.judge_hallucinations(cases))
            _log_coverage("task A (hallucination)", judge, runs[-1])
        report["hallucination"] = hallucination_metrics(runs[0], judge=judges[0].judge)
        report["hallucination"]["inter_judge"] = (
            hallucination_agreement(
                runs[0],
                runs[1],
                primary_judge=judges[0].judge,
                secondary_judge=judges[1].judge,
                min_reportable_kappa=config.min_reportable_kappa,
            )
            if len(runs) > 1
            else None
        )
        if args.include_records:
            report["hallucination"]["records"] = [record.model_dump() for record in runs[0]]

    if args.task in {"severity", "all"}:
        if not args.fact_metrics or not args.gold:
            raise ValueError("The severity task requires --fact-metrics and --gold")
        fact_metrics = load_fact_metrics(args.fact_metrics)
        gold = load_gold(args.gold, case_ids=sorted(predictions))
        mismatches = collect_mismatches(fact_metrics, gold, predictions)
        runs = []
        for judge in judges:
            logger.info("task B (severity): judging %d mismatches with %s", len(mismatches), judge.judge.model)
            runs.append(await judge.judge_severity(mismatches))
            _log_coverage("task B (severity)", judge, runs[-1])
        report["severity"] = severity_metrics(
            runs[0],
            evaluated_fact_count(fact_metrics),
            judge=judges[0].judge,
        )
        report["severity"]["inter_judge"] = (
            severity_agreement(
                runs[0],
                runs[1],
                primary_judge=judges[0].judge,
                secondary_judge=judges[1].judge,
                min_reportable_kappa=config.min_reportable_kappa,
            )
            if len(runs) > 1
            else None
        )
        if args.include_records:
            report["severity"]["records"] = [record.model_dump() for record in runs[0]]

    destination = Path(args.output) if args.output else allocate_output_path(config.primary)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["output_path"] = str(destination)
    logger.info("report written to %s in %.1fs", destination, time.perf_counter() - started)
    return report


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Run the advisory SOAP LLM-as-judge suite.")
    run_dir = latest_run_dir()
    fact_metrics = run_dir / "fact_metrics.json" if run_dir else None
    result.add_argument("--task", choices=("hallucination", "severity", "all"), default="all")
    result.add_argument(
        "--predictions",
        type=Path,
        default=run_dir / "raw" if run_dir else None,
        required=run_dir is None,
        help=f"Benchmark raw artifact directory or file. Default: {run_dir / 'raw' if run_dir else 'no run found'}",
    )
    result.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help=f"aci-benchmark-vi directory holding transcripts. Default: {DEFAULT_SOURCE}",
    )
    result.add_argument(
        "--gold",
        type=Path,
        default=DEFAULT_GOLD,
        help=f"fact-gold-vi directory, used by --task severity/all. Default: {DEFAULT_GOLD}",
    )
    result.add_argument(
        "--fact-metrics",
        type=Path,
        default=fact_metrics if fact_metrics and fact_metrics.exists() else None,
        help="fact_gold report built with --include-cases. Defaults to the run's own fact_metrics.json.",
    )
    result.add_argument(
        "--output",
        type=Path,
        default=None,
        help=("Report path. Omit to reserve the next llm-judge_<model>_<n>.json under benchmarks/outputs."),
    )
    result.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_JUDGE_CONFIG_PATH,
        help=f"Judge configuration YAML. Default: {DEFAULT_JUDGE_CONFIG_PATH}",
    )
    result.add_argument("--judge-provider", default=None, help="Override config primary.provider.")
    result.add_argument("--judge-model", default=None, help="Override config primary.model.")
    result.add_argument("--second-judge-provider", default=None, help="Override config secondary.provider.")
    result.add_argument("--second-judge-model", default=None, help="Override config secondary.model.")
    result.add_argument(
        "--no-second-judge",
        action="store_true",
        help="Skip the second judge. Cheaper, but the report carries no reliability evidence.",
    )
    result.add_argument("--case-id", action="append", default=[])
    result.add_argument("--limit", type=int, default=None)
    result.add_argument("--max-concurrency", type=int, default=None, help="Override config max_concurrency.")
    result.add_argument("--include-records", action="store_true", help="Write every verdict for manual audit.")
    result.add_argument("--verbose", action="store_true", help="Log every batch, not just per-task progress.")
    result.add_argument("--quiet", action="store_true", help="Silence progress logs; stdout keeps the JSON line.")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if not args.quiet:
        _configure_logging(args.verbose)
    try:
        report = asyncio.run(run(args))
    except (OSError, ValueError, JudgeConfigError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps({"status": "ok", "output": report["output_path"], "scope": report["scope"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
