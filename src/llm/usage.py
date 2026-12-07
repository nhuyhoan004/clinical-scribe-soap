import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True, slots=True)
class UsageContext:
    benchmark_run_id: str | None = None
    case_id: str | None = None


_USAGE_CONTEXT: ContextVar[UsageContext] = ContextVar("llm_usage_context", default=UsageContext())


@contextmanager
def bind_usage_context(*, benchmark_run_id: str | None = None, case_id: str | None = None) -> Iterator[None]:
    """Attach non-PHI benchmark correlation to all LLM calls in this async context."""

    token = _USAGE_CONTEXT.set(UsageContext(benchmark_run_id=benchmark_run_id, case_id=case_id))
    try:
        yield
    finally:
        _USAGE_CONTEXT.reset(token)


class DailyUsageLogger:
    def __init__(self, log_dir: str | Path = "logs"):
        self.log_dir = Path(log_dir)
        self.path = self.log_dir / "llm_usage.jsonl"

    def log(
        self,
        provider: str,
        model: str,
        prompt_tokens: int | None = 0,
        completion_tokens: int | None = 0,
        cost_usd: float | None = 0.0,
        latency_ms: float | None = None,
        attempts: int = 1,
        purpose: str | None = None,
        stage: str | None = None,
        decision: str | None = None,
        *,
        logical_request_id: str | None = None,
        response_model: str | None = None,
        provider_sequence: int = 1,
        attempt_index: int | None = None,
        status: str = "success",
        cached_input_tokens: int | None = 0,
        token_source: str = "provider",
        error_type: str | None = None,
        finish_reason: str | None = None,
        response_id: str | None = None,
        refusal_detected: bool | None = None,
        benchmark_run_id: str | None = None,
        case_id: str | None = None,
    ) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        context = _USAGE_CONTEXT.get()
        total_tokens = (
            prompt_tokens + completion_tokens if prompt_tokens is not None and completion_tokens is not None else None
        )
        record = {
            "schema_version": "2.0",
            "timestamp": datetime.now(UTC).isoformat(),
            "benchmark_run_id": benchmark_run_id or context.benchmark_run_id,
            "case_id": case_id or context.case_id,
            "logical_request_id": logical_request_id,
            "provider": provider,
            "requested_model": model,
            "response_model": response_model,
            "provider_sequence": provider_sequence,
            "attempt_index": attempt_index or attempts,
            "status": status,
            "input_tokens": prompt_tokens,
            "cached_input_tokens": cached_input_tokens,
            "output_tokens": completion_tokens,
            "token_source": token_source,
            "error_type": error_type,
            "finish_reason": finish_reason,
            "response_id": response_id,
            # Boolean only: never persist the provider's free-text refusal.
            "refusal_detected": refusal_detected,
            # Legacy aliases remain during the v1/v2 transition.
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
            "attempts": attempt_index or attempts,
            "purpose": purpose,
            "stage": stage,
            "decision": decision,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def daily_total(self, day: date | None = None) -> dict:
        target = day or datetime.now(UTC).date()
        total_tokens = 0
        cost_usd = 0.0
        if not self.path.exists():
            return {"date": target.isoformat(), "total_tokens": 0, "cost_usd": 0.0}

        for line in self.path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if datetime.fromisoformat(record["timestamp"]).date() == target:
                total_tokens += int(record.get("total_tokens") or 0)
                cost_usd += float(record.get("cost_usd") or 0.0)
        return {"date": target.isoformat(), "total_tokens": total_tokens, "cost_usd": cost_usd}


class PhaseTimingLogger:
    """Write non-PHI critical-path spans correlated to a benchmark case."""

    def __init__(self, log_dir: str | Path = "logs"):
        self.log_dir = Path(log_dir)
        self.path = self.log_dir / "phase_timings.jsonl"

    def log(
        self,
        phase: str,
        wall_latency_ms: float,
        metadata: dict[str, object] | None = None,
        *,
        benchmark_run_id: str | None = None,
        case_id: str | None = None,
    ) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        context = _USAGE_CONTEXT.get()
        ended_at = datetime.now(UTC)
        started_at = ended_at - timedelta(milliseconds=max(0.0, wall_latency_ms))
        record = {
            "schema_version": "1.0",
            "benchmark_run_id": benchmark_run_id or context.benchmark_run_id,
            "case_id": case_id or context.case_id,
            "phase": phase,
            "started_at": started_at.isoformat(),
            "ended_at": ended_at.isoformat(),
            "wall_latency_ms": round(max(0.0, wall_latency_ms), 3),
            **(metadata or {}),
        }
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


__all__ = ["DailyUsageLogger", "PhaseTimingLogger", "UsageContext", "bind_usage_context"]
