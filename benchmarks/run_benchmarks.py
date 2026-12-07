"""Run the ICD, SOAP, or complete Clinical Scribe SOAP benchmark suite."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICD_STAGES = (
    "all",
    "stage_1_lexical",
    "stage_2_lexical_safety",
    "stage_3_dense",
    "stage_4_hybrid_rrf",
    "stage_5_hybrid_rerank",
)
ICD_PROFILES = (
    "all",
    "pgvector",
    "e5_single",
    "bge_single",
    "bge_multiview",
    "bge_multiview_query_fallback",
)
SOAP_VARIANTS = ("configured", "A0", "A1", "A2", "A3", "A4", "A5", "A6")


def build_icd_command(args: argparse.Namespace) -> list[str]:
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "src.icd.benchmark",
        "--stage",
        args.icd_stage,
        "--profile",
        args.icd_profile,
    ]
    for option, value in (
        ("--gold", args.icd_gold),
        ("--source", args.icd_source),
        ("--cache", args.icd_cache),
        ("--final-top-k", args.icd_final_top_k),
        ("--output", args.icd_output),
    ):
        if value is not None:
            command.extend((option, str(value)))
    return command


def build_soap_command(args: argparse.Namespace) -> list[str]:
    command = [sys.executable, "-X", "utf8", "-m", "benchmarks.aci_soap_benchmark"]
    for option, value in (
        ("--input", args.soap_input),
        ("--manifest", args.soap_manifest),
        ("--output", args.soap_output),
        ("--limit", args.soap_limit),
        ("--sample-size", args.soap_sample_size),
        ("--sample-seed", args.soap_sample_seed),
        ("--variant", args.soap_variant),
    ):
        if value is not None:
            command.extend((option, str(value)))
    for case_id in args.soap_case_id:
        command.extend(("--case-id", case_id))
    has_soap_selection = args.soap_limit is not None or args.soap_sample_size is not None or bool(args.soap_case_id)
    if args.soap_all_cases or not has_soap_selection:
        command.append("--all-cases")
    if args.soap_debug:
        command.append("--debug")
    if args.soap_skip_evaluation:
        command.append("--skip-evaluation")
    return command


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Run ICD and SOAP benchmarks from one entry point.")
    result.add_argument("target", nargs="?", choices=("all", "icd", "soap"), default="all")
    result.add_argument("--dry-run", action="store_true", help="Print commands without executing them.")

    icd = result.add_argument_group("ICD benchmark")
    icd.add_argument("--icd-stage", choices=ICD_STAGES, default="stage_5_hybrid_rerank")
    icd.add_argument("--icd-profile", choices=ICD_PROFILES, default="pgvector")
    icd.add_argument("--icd-gold", type=Path)
    icd.add_argument("--icd-source", type=Path)
    icd.add_argument("--icd-cache", type=Path)
    icd.add_argument("--icd-final-top-k", type=int, default=10)
    icd.add_argument("--icd-output", type=Path)

    soap = result.add_argument_group("SOAP benchmark")
    soap.add_argument("--soap-input", type=Path)
    soap.add_argument("--soap-manifest", type=Path)
    soap.add_argument("--soap-output", type=Path)
    soap.add_argument("--soap-limit", type=int)
    soap.add_argument("--soap-sample-size", type=int)
    soap.add_argument("--soap-sample-seed", type=int)
    soap.add_argument("--soap-case-id", action="append", default=[])
    soap.add_argument("--soap-variant", choices=SOAP_VARIANTS)
    soap.add_argument("--soap-all-cases", action="store_true")
    soap.add_argument("--soap-debug", action="store_true")
    soap.add_argument("--soap-skip-evaluation", action="store_true")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    commands = []
    if args.target in {"all", "icd"}:
        commands.append(("ICD", build_icd_command(args)))
    if args.target in {"all", "soap"}:
        commands.append(("SOAP", build_soap_command(args)))

    exit_code = 0
    for name, command in commands:
        print(f"[{name}] {subprocess.list2cmdline(command)}", flush=True)
        if args.dry_run:
            continue
        completed = subprocess.run(command, cwd=ROOT, check=False)
        if completed.returncode:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
