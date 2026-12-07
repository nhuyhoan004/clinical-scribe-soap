"""Load and validate the judge configuration.

The one rule this module actually enforces is that the judge is not the model
being judged.  What the judge scores is ``clinical_events`` from the extraction
step, and ``config/llm.yaml`` pins that step to a model.  (SOAP composition runs
deterministic in the current config, so the note text itself has no LLM behind
it -- the extraction model is the one whose output is on trial.)  Scoring a
model's own output with itself measures self-preference as much as quality, and
the mistake is invisible in the resulting numbers -- they simply come out
flattering.  Refusing it at load time is the only point where it is cheap to catch.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.config import get_settings
from src.evaluation.models import JudgeModel
from src.llm.config_file import load_llm_config

DEFAULT_JUDGE_CONFIG_PATH = Path(__file__).with_name("judge.yaml")

_DEFAULTS: dict[str, Any] = {
    "allow_self_judge": False,
    "min_reportable_kappa": 0.6,
    "hallucination_batch_size": 20,
    "severity_batch_size": 15,
    "timeout_seconds": 120.0,
    "retries": 1,
    "max_concurrency": 4,
}


class JudgeConfigError(ValueError):
    """The judge configuration cannot produce a report worth reading."""


@dataclass(frozen=True, slots=True)
class JudgeSuiteConfig:
    primary: JudgeModel
    secondary: JudgeModel | None
    allow_self_judge: bool
    min_reportable_kappa: float
    hallucination_batch_size: int
    severity_batch_size: int
    timeout_seconds: float
    retries: int
    max_concurrency: int

    def as_dict(self) -> dict[str, Any]:
        """Provenance block for the report: the settings that produced it."""

        return {
            "primary": self.primary.as_dict(),
            "secondary": self.secondary.as_dict() if self.secondary else None,
            "allow_self_judge": self.allow_self_judge,
            "min_reportable_kappa": self.min_reportable_kappa,
            "hallucination_batch_size": self.hallucination_batch_size,
            "severity_batch_size": self.severity_batch_size,
            "timeout_seconds": self.timeout_seconds,
            "retries": self.retries,
            "max_concurrency": self.max_concurrency,
        }


def generating_model() -> str:
    """The model that produces the clinical events being judged.

    That is the workflow model in ``config/llm.yaml``: the extraction step calls
    it, and its output is exactly what the judge scores.
    """

    settings = get_settings()
    config = load_llm_config(settings.llm_config_path)
    return str(config.get("model") or settings.llm_model or "").strip()


def _judge_model(payload: Any, field: str) -> JudgeModel | None:
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise JudgeConfigError(f"Judge config field '{field}' must be a mapping with 'provider' and 'model'")
    provider = str(payload.get("provider") or "").strip()
    model = str(payload.get("model") or "").strip()
    if not provider or not model:
        raise JudgeConfigError(f"Judge config field '{field}' needs both 'provider' and 'model'")
    return JudgeModel(provider=provider, model=model)


def load_judge_config(path: str | Path | None = None) -> JudgeSuiteConfig:
    """Read the judge YAML, apply defaults, then validate it."""

    config_path = Path(path) if path else DEFAULT_JUDGE_CONFIG_PATH
    if not config_path.exists():
        raise JudgeConfigError(f"Judge config does not exist: {config_path}")
    raw = load_llm_config(config_path)
    primary = _judge_model(raw.get("primary"), "primary")
    if primary is None:
        raise JudgeConfigError(f"Judge config has no 'primary' judge: {config_path}")
    values = {key: raw.get(key, default) for key, default in _DEFAULTS.items()}
    return validate(
        JudgeSuiteConfig(
            primary=primary,
            secondary=_judge_model(raw.get("secondary"), "secondary"),
            allow_self_judge=bool(values["allow_self_judge"]),
            min_reportable_kappa=float(values["min_reportable_kappa"]),
            hallucination_batch_size=int(values["hallucination_batch_size"]),
            severity_batch_size=int(values["severity_batch_size"]),
            timeout_seconds=float(values["timeout_seconds"]),
            retries=int(values["retries"]),
            max_concurrency=int(values["max_concurrency"]),
        )
    )


def apply_overrides(
    config: JudgeSuiteConfig,
    *,
    judge_provider: str | None = None,
    judge_model: str | None = None,
    second_judge_provider: str | None = None,
    second_judge_model: str | None = None,
    max_concurrency: int | None = None,
    no_second_judge: bool = False,
) -> JudgeSuiteConfig:
    """Apply per-run CLI overrides on top of the committed configuration."""

    primary = JudgeModel(
        provider=judge_provider or config.primary.provider,
        model=judge_model or config.primary.model,
    )
    if no_second_judge:
        secondary = None
    elif second_judge_model:
        secondary = JudgeModel(
            provider=second_judge_provider or (config.secondary.provider if config.secondary else primary.provider),
            model=second_judge_model,
        )
    elif second_judge_provider and config.secondary:
        secondary = JudgeModel(provider=second_judge_provider, model=config.secondary.model)
    else:
        secondary = config.secondary
    return validate(
        replace(
            config,
            primary=primary,
            secondary=secondary,
            max_concurrency=max_concurrency or config.max_concurrency,
        )
    )


def validate(config: JudgeSuiteConfig) -> JudgeSuiteConfig:
    """Reject configurations whose output could not honestly be reported."""

    if config.hallucination_batch_size < 1 or config.severity_batch_size < 1:
        raise JudgeConfigError("Judge batch sizes must be at least 1")
    if config.max_concurrency < 1:
        raise JudgeConfigError("max_concurrency must be at least 1")
    if not 0.0 <= config.min_reportable_kappa <= 1.0:
        raise JudgeConfigError("min_reportable_kappa must be between 0.0 and 1.0")
    if config.secondary is not None and config.secondary == config.primary:
        raise JudgeConfigError(
            "The secondary judge is identical to the primary. Agreement between a model and itself "
            "measures decoding noise, not reliability. Use a different model or set it to null."
        )
    if not config.allow_self_judge:
        generator = generating_model()
        if generator and config.primary.model == generator:
            raise JudgeConfigError(
                f"The judge model '{config.primary.model}' is the model that extracts the clinical "
                f"events being judged (config/llm.yaml). Self-judging measures self-preference as much "
                f"as quality. Pick another model, or set allow_self_judge: true to do it deliberately."
            )
    return config
