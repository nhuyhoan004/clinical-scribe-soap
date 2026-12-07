"""Advisory LLM-as-judge evaluation for the SOAP pipeline.

Scope is deliberately narrow: only the two things ``benchmarks/metrics`` cannot
measure -- transcript-grounded hallucination and the clinical severity of an
already-detected mismatch.  Nothing here participates in a release gate.
"""

from src.evaluation.artifacts import JudgeCase, JudgedStatement, build_judge_cases
from src.evaluation.config import (
    DEFAULT_JUDGE_CONFIG_PATH,
    JudgeConfigError,
    JudgeSuiteConfig,
    apply_overrides,
    load_judge_config,
)
from src.evaluation.judge import SOAPJudge, build_judge_gateway
from src.evaluation.mismatches import Mismatch, collect_mismatches
from src.evaluation.models import HallucinationRecord, JudgeModel, SeverityRecord
from src.evaluation.scoring import (
    cohens_kappa,
    hallucination_agreement,
    hallucination_metrics,
    severity_agreement,
    severity_metrics,
)

__all__ = [
    "DEFAULT_JUDGE_CONFIG_PATH",
    "HallucinationRecord",
    "JudgeConfigError",
    "JudgeCase",
    "JudgeModel",
    "JudgeSuiteConfig",
    "JudgedStatement",
    "Mismatch",
    "SOAPJudge",
    "SeverityRecord",
    "apply_overrides",
    "build_judge_cases",
    "build_judge_gateway",
    "cohens_kappa",
    "collect_mismatches",
    "hallucination_agreement",
    "hallucination_metrics",
    "load_judge_config",
    "severity_agreement",
    "severity_metrics",
]
