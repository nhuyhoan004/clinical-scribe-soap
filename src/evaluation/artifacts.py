"""Load benchmark artifacts for the judge.

Prediction and gold loading deliberately mirror ``benchmarks.metrics.fact_gold``
in *ordering*: the severity task consumes ``unmatched_prediction_indices`` from
that evaluator's report, and those indices only mean anything against an
identically ordered event list.  The logic is duplicated rather than imported
because ``src`` must not depend on ``benchmarks``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CASE_ID_RE = re.compile(r"D2N\d+-aci", re.IGNORECASE)
_SKIPPED_ARTIFACTS = frozenset({"manifest.json", "metrics.json", "performance.json", "run_summary.json"})


@dataclass(frozen=True, slots=True)
class JudgedStatement:
    """One predicted clinical event flattened into a judgeable sentence."""

    fact_id: str
    prediction_index: int
    statement: str
    event_type: str


@dataclass(frozen=True, slots=True)
class JudgeCase:
    case_id: str
    transcript: str
    statements: tuple[JudgedStatement, ...]


def _case_id(payload: Mapping[str, Any], path: Path) -> str | None:
    for container in (payload, payload.get("state")):
        if not isinstance(container, Mapping):
            continue
        for key in ("case_id", "encounter_id", "workflow_run_id"):
            value = container.get(key)
            if isinstance(value, str) and CASE_ID_RE.fullmatch(value.strip()):
                return value.strip()
    match = CASE_ID_RE.search(path.stem)
    return match.group(0) if match else None


def _clinical_events(payload: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    containers: list[Any] = [payload]
    containers.extend(
        payload[key] for key in ("state", "output", "result", "response") if isinstance(payload.get(key), Mapping)
    )
    for container in containers:
        event_payload = container.get("clinical_events") if isinstance(container, Mapping) else None
        if isinstance(event_payload, Mapping) and isinstance(event_payload.get("events"), list):
            return [event for event in event_payload["events"] if isinstance(event, dict)]
        if isinstance(event_payload, list):
            return [event for event in event_payload if isinstance(event, dict)]
        if isinstance(container, Mapping) and isinstance(container.get("events"), list):
            return [event for event in container["events"] if isinstance(event, dict)]
    return None


def load_predictions(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Return ``case_id -> clinical events`` in fact_gold prediction order."""

    source = Path(path)
    if not source.exists():
        raise ValueError(f"Prediction input does not exist: {source}")
    files = [source] if source.is_file() else sorted((*source.rglob("*.json"), *source.rglob("*.jsonl")))
    records: dict[str, list[dict[str, Any]]] = {}
    for file_path in files:
        if file_path.name in _SKIPPED_ARTIFACTS:
            continue
        payloads = (
            [json.loads(line) for line in file_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if file_path.suffix.casefold() == ".jsonl"
            else [json.loads(file_path.read_text(encoding="utf-8"))]
        )
        for payload in payloads:
            if not isinstance(payload, Mapping):
                continue
            case_id = _case_id(payload, file_path)
            events = _clinical_events(payload)
            if case_id is None or events is None:
                continue
            if case_id in records:
                raise ValueError(f"Duplicate clinical-event artifact for {case_id}: {file_path}")
            records[case_id] = events
    if not records:
        raise ValueError(f"No clinical_events artifacts found: {source}")
    return records


def load_transcripts(path: str | Path, *, case_ids: Sequence[str] = ()) -> dict[str, str]:
    """Return ``case_id -> transcript text`` from the aci-benchmark-vi source."""

    root = Path(path)
    if not root.is_dir():
        raise ValueError(f"Benchmark source directory does not exist: {root}")
    selected = {value.strip() for value in case_ids if value.strip()}
    transcripts: dict[str, str] = {}
    for case_path in sorted(root.glob("*.json")):
        if case_path.name in _SKIPPED_ARTIFACTS:
            continue
        payload = json.loads(case_path.read_text(encoding="utf-8"))
        case_id = str(payload.get("case_id") or "").strip()
        if not case_id or (selected and case_id not in selected):
            continue
        transcript = payload.get("transcript")
        text = transcript.get("text") if isinstance(transcript, Mapping) else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Benchmark case has no transcript text: {case_path}")
        transcripts[case_id] = text
    missing = sorted(selected - set(transcripts))
    if missing:
        raise ValueError("Transcript is unavailable for case IDs: " + ", ".join(missing))
    if not transcripts:
        raise ValueError(f"Transcript selection is empty: {root}")
    return transcripts


def load_gold(path: str | Path, *, case_ids: Sequence[str] = ()) -> dict[str, dict[str, Any]]:
    """Load fact-gold cases, verifying the manifest checksum like fact_gold does."""

    root = Path(path)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Fact-gold manifest does not exist: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = {value.strip() for value in case_ids if value.strip()}
    records: dict[str, dict[str, Any]] = {}
    for item in manifest.get("cases", []):
        case_id = str(item.get("case_id") or "")
        if selected and case_id not in selected:
            continue
        case_path = root / str(item.get("file") or "")
        if not case_path.is_file():
            raise ValueError(f"Missing fact-gold case: {case_path}")
        expected_hash = item.get("sha256")
        if expected_hash and hashlib.sha256(case_path.read_bytes()).hexdigest() != expected_hash:
            raise ValueError(f"Fact-gold checksum mismatch: {case_path}")
        records[case_id] = json.loads(case_path.read_text(encoding="utf-8"))
    missing = sorted(selected - set(records))
    if missing:
        raise ValueError("Fact gold is unavailable for case IDs: " + ", ".join(missing))
    return records


def event_statement(event: Mapping[str, Any]) -> str:
    """Render one clinical event as a single self-contained Vietnamese sentence.

    ``display_text`` is preferred because it already carries polarity and subject.
    The concept alone would strip the negation, and a judge cannot detect a
    polarity hallucination in a statement whose negation was deleted before the
    model ever saw it.
    """

    text = str(event.get("display_text") or "").strip() or str(event.get("concept") or "").strip()
    qualifiers = [
        f"{qualifier.get('type')}={qualifier.get('raw_value')}"
        for qualifier in event.get("qualifiers") or []
        if isinstance(qualifier, Mapping) and qualifier.get("raw_value")
    ]
    suffix = f" [{'; '.join(qualifiers)}]" if qualifiers else ""
    return f"{text}{suffix}".strip()


def build_judge_cases(
    predictions: Mapping[str, list[dict[str, Any]]],
    transcripts: Mapping[str, str],
) -> list[JudgeCase]:
    """Pair predicted events with their transcript, skipping unusable events."""

    cases: list[JudgeCase] = []
    for case_id in sorted(set(predictions) & set(transcripts)):
        statements = tuple(
            JudgedStatement(
                fact_id=str(event.get("event_id") or f"idx_{index}"),
                prediction_index=index,
                statement=statement,
                event_type=str(event.get("event_type") or "unknown"),
            )
            for index, event in enumerate(predictions[case_id])
            if (statement := event_statement(event))
        )
        if statements:
            cases.append(JudgeCase(case_id=case_id, transcript=transcripts[case_id], statements=statements))
    if not cases:
        raise ValueError("No case has both predicted clinical events and a transcript")
    return cases
