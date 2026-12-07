from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from time import perf_counter
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel

from src.extraction.event_models import (
    CandidateEventsLLMOutput,
    CandidateTurnExtraction,
    ClinicalEventsOutput,
    EventExtractionIssue,
    ProviderEventsLLMOutput,
)
from src.extraction.extractor_support import (
    DEFAULT_BATCH_TURN_LIMIT,
    MAX_ESTIMATED_CLAUSES,
    MAX_RECOVERY_CLAUSES,
    MAX_TARGET_CHARS,
    MAX_TARGET_TURNS,
    NON_ASSERTIVE_CLINICAL_RE,
    RECOVERY_RESERVE_SECONDS,
    SOCIAL_OR_ADMIN_RE,
    CoverageObligation,
    TargetSlice,
    _audit_grounded_obligations,
    _build_clause_ledger,
    _clinical_cue_kind,
    _code_owned_short_answer_turn,
    _completion_budget,
    _composite_evidence_fragments,
    _estimated_clause_count,
    _hydrate_provider_response,
    _is_clinical_short_answer,
    _is_pure_question,
    _mark_clause_coverage,
    _mark_initial_batch_complete,
    _materialize_sparse_turns,
    _merge_batch_turns,
    _recovery_priority,
    _recovery_windows_for_clause,
    _RequestBatch,
    _safe_error_message,
    _same_source_text,
    _source_anchors,
    _split_target_span,
)
from src.extraction.grounding import resolve_and_ground_clinical_events
from src.llm.base import LLMProviderError
from src.llm.gateway import LLMGateway
from src.llm.prompts import get_prompt
from src.llm.request import LLMRequest
from src.transcript import TranscriptNormalizationResult, normalize_transcript

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class _BatchResult:
    turns: tuple[CandidateTurnExtraction, ...] = ()
    issues: tuple[EventExtractionIssue, ...] = ()
    failed: frozenset[int] = frozenset()
    covered: frozenset[int] = frozenset()
    composite_fragments: tuple[tuple[int, tuple[str, ...]], ...] = ()


@dataclass
class _ExtractionState:
    turns: list[CandidateTurnExtraction] = field(default_factory=list)
    issues: list[EventExtractionIssue] = field(default_factory=list)
    failed_turns: set[int] = field(default_factory=set)
    processed_turns: set[int] = field(default_factory=set)
    composite_fragments: dict[int, list[str]] = field(default_factory=dict)

    def add(self, result: _BatchResult) -> None:
        self.turns.extend(result.turns)
        self.issues.extend(result.issues)
        self.failed_turns.update(result.failed)
        self.processed_turns.update(result.covered)
        for turn_index, fragments in result.composite_fragments:
            current = self.composite_fragments.setdefault(turn_index, [])
            current.extend(fragment for fragment in fragments if fragment not in current)


@dataclass(frozen=True)
class _SparseScheduleResult:
    initial_timed_out: bool
    initial_latency_ms: float
    initial_completed_at_launch: int
    initial_completed_by_deadline: int
    recovery_batches: tuple[tuple[TargetSlice, ...], ...]
    recovery_timed_out: bool
    recovery_latency_ms: float
    recovery_launched_with_initial_pending: bool


class StructuredEventLLM(Protocol):
    async def structured(self, prompt: str | LLMRequest, output_schema: type[T]) -> T:
        """Return a Pydantic-validated structured response."""


class ProviderBatchExecutor:
    """Own the shared v5 provider call, hydration and failure mapping."""

    def __init__(self, gateway: StructuredEventLLM, semaphore: asyncio.Semaphore):
        self.gateway = gateway
        self.semaphore = semaphore

    async def run(
        self,
        request: LLMRequest,
        normalization: TranscriptNormalizationResult,
        batch: _RequestBatch,
        *,
        failure_severity: Literal["warning", "critical"],
        recovery_result: bool,
    ) -> _BatchResult:
        expected_source_indices = list(dict.fromkeys(batch.source_indices()))
        provider_input = (
            request
            if isinstance(self.gateway, LLMGateway) or getattr(self.gateway, "supports_llm_request", False)
            else request.legacy_prompt()
        )
        try:
            async with self.semaphore:
                provider_response = await self.gateway.structured(
                    provider_input,
                    ProviderEventsLLMOutput,
                )
            response = _hydrate_provider_response(
                provider_response,
                normalization,
                target_text_by_index=batch.text_by_index(),
                source_turn_index_by_index=batch.source_by_index(),
                source_span_by_index=batch.span_by_index(),
            )
        except LLMProviderError as error:
            return SparseV5Extractor._failed_call_result(
                error,
                expected_source_indices,
                "llm_error",
                critical=failure_severity == "critical",
            )
        except Exception as error:
            return SparseV5Extractor._failed_call_result(
                error,
                expected_source_indices,
                "structured_output_error",
                critical=failure_severity == "critical",
            )
        return SparseV5Extractor._validate_batch_response(
            response,
            expected_source_indices,
            failure_severity=failure_severity,
            recovery_result=recovery_result,
        )


class SparseV5Extractor:
    """The only extraction workflow: sparse v5 plus deterministic hydration."""

    def __init__(
        self,
        gateway: StructuredEventLLM | None = None,
        *,
        batch_turn_limit: int = DEFAULT_BATCH_TURN_LIMIT,
        max_concurrency: int = 8,
        recovery_mode: Literal["blocking", "high_risk", "disabled"] | None = None,
        latency_budget_seconds: float | None = 22.0,
        phase_observer: Callable[[str, float, dict[str, object]], None] | None = None,
    ):
        if isinstance(batch_turn_limit, bool) or not isinstance(batch_turn_limit, int) or batch_turn_limit <= 0:
            raise ValueError("batch_turn_limit must be a positive integer")
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int) or max_concurrency <= 0:
            raise ValueError("max_concurrency must be a positive integer")
        if latency_budget_seconds is not None and (
            isinstance(latency_budget_seconds, bool) or latency_budget_seconds <= 0
        ):
            raise ValueError("latency_budget_seconds must be a positive number or None")
        selected_recovery_mode = recovery_mode or "blocking"
        if selected_recovery_mode not in {"blocking", "high_risk", "disabled"}:
            raise ValueError("recovery_mode must be blocking, high_risk, or disabled")
        self.gateway = gateway or LLMGateway()
        self.batch_turn_limit = batch_turn_limit
        self.max_concurrency = max_concurrency
        self.recovery_mode = selected_recovery_mode
        self.latency_budget_seconds = latency_budget_seconds
        self.phase_observer = phase_observer

    async def extract(
        self,
        transcript: str,
        normalization: TranscriptNormalizationResult | None = None,
        safety_identifier: str | None = None,
    ) -> ClinicalEventsOutput:
        extraction_started = perf_counter()
        normalized = self._prepare_transcript(transcript, normalization)
        initial_limit = max(1, self.max_concurrency - 1) if self.max_concurrency > 1 else 1
        initial_executor = ProviderBatchExecutor(self.gateway, asyncio.Semaphore(initial_limit))
        recovery_executor = ProviderBatchExecutor(self.gateway, asyncio.Semaphore(1))
        state = _ExtractionState()
        deadline_at = self._deadline_at(extraction_started)

        initial_targets, code_owned_turns = self._initial_targets(normalized)
        clause_ledger = _build_clause_ledger(normalized, set(initial_targets))
        state.turns.extend(code_owned_turns)
        state.processed_turns.update(turn.turn_index for turn in code_owned_turns)
        initial_batches = self._sparse_request_specs(normalized, initial_targets, clause_ledger)
        schedule = await self._run_sparse_schedule(
            normalized,
            initial_batches,
            clause_ledger,
            state,
            initial_executor,
            recovery_executor,
            deadline_at=deadline_at,
            safety_identifier=safety_identifier,
        )
        _mark_clause_coverage(clause_ledger, state.turns)
        initial_metadata = {
            "batch_count": len(initial_batches),
            "max_batch_chars": max((batch.chars() for batch in initial_batches), default=0),
            "target_turn_count": sum(len(batch.turn_indices) for batch in initial_batches),
            "processed_turn_count": len(state.processed_turns),
            "total_clause_count": len(clause_ledger),
            "mandatory_obligation_count": sum(clause.mandatory for clause in clause_ledger),
            "filtered_clause_count": sum(clause.status == "non_obligation" for clause in clause_ledger),
            "covered_clause_count": sum(clause.status == "covered" for clause in clause_ledger),
            "recovery_pending_clause_count": sum(clause.status == "recovery_pending" for clause in clause_ledger),
            "composite_rejected_count": sum(len(value) for value in state.composite_fragments.values()),
            "latency_budget_seconds": self.latency_budget_seconds,
            "deadline_exceeded": schedule.initial_timed_out,
            "contract_mode": "sparse_v5",
            "completed_batch_count_at_recovery_launch": schedule.initial_completed_at_launch,
            "completed_batch_count_by_deadline": schedule.initial_completed_by_deadline,
            "recovery_launched_with_initial_pending": schedule.recovery_launched_with_initial_pending,
        }
        self._emit_phase("extraction_initial", schedule.initial_latency_ms, initial_metadata)

        recovery_batches = list(schedule.recovery_batches)
        recovery_timed_out = schedule.recovery_timed_out
        _mark_clause_coverage(clause_ledger, state.turns)
        if recovery_batches:
            recovery_metadata = {
                "batch_count": len(recovery_batches),
                "target_turn_count": len(recovery_batches[0]),
                "recovery_mode": self.recovery_mode,
                "deadline_exceeded": recovery_timed_out,
                "recovery_clause_count": len(recovery_batches[0]),
                "recovery_selected_obligation_count": sum(clause.recovery_selected for clause in clause_ledger),
                "recovery_capacity_exceeded_count": sum(
                    clause.status == "recovery_pending" and clause.mandatory and not clause.recovery_selected
                    for clause in clause_ledger
                ),
            }
            self._emit_phase("extraction_recovery", schedule.recovery_latency_ms, recovery_metadata)

        uncovered = [clause for clause in clause_ledger if clause.status == "recovery_pending" and clause.mandatory]
        unresolved_by_turn: dict[int, list[str]] = {}
        for clause in uncovered:
            clause.status = "unresolved"
            unresolved_by_turn.setdefault(clause.turn_index, []).append(clause.text)
            capacity_exceeded = bool(recovery_batches) and not clause.recovery_selected
            state.issues.append(
                EventExtractionIssue(
                    turn_index=clause.turn_index,
                    raw_quote=clause.text,
                    issue_type=("recovery_capacity_exceeded" if capacity_exceeded else "uncovered_clinical_clause"),
                    severity="critical",
                    message=(
                        "Mandatory clinical obligation was not selected because the single recovery "
                        "request reached its clause or character capacity."
                        if capacity_exceeded
                        else "Clinical obligation remained uncovered after the single sparse recovery wave."
                    ),
                )
            )
        state.turns.extend(
            CandidateTurnExtraction(
                turn_index=turn_index,
                decision="unresolved",
                events=[],
                unresolved_quotes=list(dict.fromkeys(quotes)),
            )
            for turn_index, quotes in unresolved_by_turn.items()
        )
        merged_turns = _materialize_sparse_turns(state.turns, len(normalized.turns))

        provider_failure_types = {"llm_error", "structured_output_error"}
        provider_failed_without_events = not any(turn.events for turn in merged_turns) and any(
            issue.severity == "critical" and issue.issue_type in provider_failure_types for issue in state.issues
        )
        if provider_failed_without_events:
            failed_output = ClinicalEventsOutput(status="failed", issues=state.issues)
            self._observe_phase(
                "extraction_total",
                extraction_started,
                {"status": "failed", "event_turn_count": 0, "event_count": 0},
            )
            return failed_output

        if not merged_turns:
            failed_output = ClinicalEventsOutput(
                status="failed",
                issues=state.issues
                or [
                    EventExtractionIssue(
                        issue_type="structured_output_error",
                        severity="critical",
                        message="Structured clinical-event output returned no turn records.",
                    )
                ],
            )
            self._observe_phase(
                "extraction_total",
                extraction_started,
                {"status": "failed", "event_turn_count": 0, "event_count": 0},
            )
            return failed_output
        response = CandidateEventsLLMOutput(turns=merged_turns)
        state.issues = self._finalize_context_output_severity(
            state.issues,
            covered_turns={turn.turn_index for turn in response.turns},
            expected_turn_count=len(normalized.turns),
        )
        result = resolve_and_ground_clinical_events(
            response,
            transcript,
            normalized,
            initial_issues=state.issues,
            suppress_missing_turns=set(range(len(normalized.turns))),
        )
        result = _audit_grounded_obligations(result, clause_ledger, transcript, normalized)
        self._observe_phase(
            "extraction_total",
            extraction_started,
            {
                "status": result.status,
                "event_turn_count": len({turn.turn_index for turn in response.turns}),
                "event_count": len(result.events),
                "total_clause_count": len(clause_ledger),
                "covered_clause_count": sum(clause.status == "covered" for clause in clause_ledger),
                "uncovered_clause_count": sum(clause.status == "unresolved" for clause in clause_ledger),
                "mandatory_obligation_count": sum(clause.mandatory for clause in clause_ledger),
                "composite_rejected_count": sum(len(value) for value in state.composite_fragments.values()),
            },
        )
        return result

    @staticmethod
    def _finalize_context_output_severity(
        issues: Sequence[EventExtractionIssue],
        *,
        covered_turns: set[int],
        expected_turn_count: int,
    ) -> list[EventExtractionIssue]:
        """Downgrade context-only output once every source turn is materialized."""

        coverage_complete = covered_turns == set(range(expected_turn_count))
        if not coverage_complete:
            return list(issues)
        return [
            issue.model_copy(update={"severity": "warning"})
            if issue.issue_type == "unexpected_context_turn_output" and issue.severity == "critical"
            else issue
            for issue in issues
        ]

    @staticmethod
    def _prepare_transcript(
        transcript: str,
        normalization: TranscriptNormalizationResult | None,
    ) -> TranscriptNormalizationResult:
        if not isinstance(transcript, str):
            raise TypeError("transcript must be a string")
        normalized = normalization or normalize_transcript(transcript)
        if normalized.original_text != transcript:
            raise ValueError("normalization.original_text must match transcript")
        return normalized

    def _deadline_at(self, extraction_started: float) -> float | None:
        if self.latency_budget_seconds is None:
            return None
        return extraction_started + self.latency_budget_seconds

    async def _run_sparse_schedule(
        self,
        normalization: TranscriptNormalizationResult,
        initial_batches: Sequence[_RequestBatch],
        clause_ledger: list[CoverageObligation],
        state: _ExtractionState,
        initial_executor: ProviderBatchExecutor,
        recovery_executor: ProviderBatchExecutor,
        *,
        deadline_at: float | None,
        safety_identifier: str | None,
    ) -> _SparseScheduleResult:
        """Run one early recovery request without discarding in-flight initial work."""

        initial_started = perf_counter()

        async def run_initial(batch: _RequestBatch) -> tuple[_BatchResult, float]:
            result = await self._run_candidate_batch(
                normalization,
                batch,
                initial_executor,
                safety_identifier=safety_identifier,
                purpose="extraction_initial",
            )
            return result, perf_counter()

        initial_tasks = {
            asyncio.create_task(run_initial(batch)): (index, batch) for index, batch in enumerate(initial_batches)
        }
        completed_initial: dict[int, tuple[_BatchResult, float]] = {}

        if not initial_tasks:
            first_done: set[asyncio.Task[tuple[_BatchResult, float]]] = set()
            first_pending: set[asyncio.Task[tuple[_BatchResult, float]]] = set()
        elif deadline_at is None:
            if initial_tasks:
                await asyncio.gather(*initial_tasks)
            first_done = set(initial_tasks)
            first_pending = set()
        else:
            budget_window = max(0.0, deadline_at - initial_started)
            recovery_reserve = min(
                RECOVERY_RESERVE_SECONDS,
                budget_window * (RECOVERY_RESERVE_SECONDS / 22.0),
            )
            launch_at = max(perf_counter(), deadline_at - recovery_reserve)
            first_done, first_pending = await asyncio.wait(
                initial_tasks,
                timeout=max(0.0, launch_at - perf_counter()),
            )
        for task in first_done:
            index, _ = initial_tasks[task]
            completed_initial[index] = task.result()
        for index in sorted(completed_initial):
            _mark_initial_batch_complete(clause_ledger, initial_batches[index])
            state.add(completed_initial[index][0])

        _mark_clause_coverage(clause_ledger, state.turns)
        recovery_batches = self._sparse_recovery_batches(normalization, clause_ledger, state)
        recovery_started = perf_counter()
        recovery_task: asyncio.Task[tuple[_BatchResult, float]] | None = None
        if recovery_batches:
            focus = recovery_batches[0]

            async def run_recovery() -> tuple[_BatchResult, float]:
                result = await self._run_recovery_batch(
                    normalization,
                    state.turns,
                    focus,
                    recovery_executor,
                    safety_identifier=safety_identifier,
                )
                return result, perf_counter()

            recovery_task = asyncio.create_task(run_recovery())

        remaining_tasks: set[asyncio.Task] = set(first_pending)
        if recovery_task is not None:
            remaining_tasks.add(recovery_task)
        if deadline_at is None:
            second_done = remaining_tasks
            if remaining_tasks:
                await asyncio.gather(*remaining_tasks)
            second_pending: set[asyncio.Task] = set()
        elif remaining_tasks:
            second_done, second_pending = await asyncio.wait(
                remaining_tasks,
                timeout=max(0.0, deadline_at - perf_counter()),
            )
        else:
            second_done, second_pending = set(), set()

        for task in second_done:
            if task is recovery_task:
                continue
            index, _ = initial_tasks[task]
            completed_initial[index] = task.result()
        added_at_launch = {initial_tasks[task][0] for task in first_done}
        for index in sorted(set(completed_initial) - added_at_launch):
            _mark_initial_batch_complete(clause_ledger, initial_batches[index])
            state.add(completed_initial[index][0])

        recovery_completed_at: float | None = None
        if recovery_task is not None and recovery_task in second_done:
            recovery_result, recovery_completed_at = recovery_task.result()
            state.add(recovery_result)

        timed_out_initial = [(index, batch) for task, (index, batch) in initial_tasks.items() if task in second_pending]
        for _, batch in sorted(timed_out_initial):
            state.add(self._timeout_result(batch.source_indices(), "initial extraction", critical=False))
        recovery_timed_out = recovery_task is not None and recovery_task in second_pending
        if recovery_timed_out:
            state.add(
                self._timeout_result(
                    [target.source_turn_index for target in recovery_batches[0]],
                    "targeted recovery",
                    critical=False,
                )
            )
        for task in second_pending:
            task.cancel()
        if second_pending:
            await asyncio.gather(*second_pending, return_exceptions=True)

        if not initial_batches:
            initial_finished_at = initial_started
        elif len(completed_initial) == len(initial_batches):
            initial_finished_at = max(completed_at for _, completed_at in completed_initial.values())
        else:
            initial_finished_at = deadline_at or perf_counter()
        if recovery_completed_at is not None:
            recovery_finished_at = recovery_completed_at
        elif recovery_batches:
            recovery_finished_at = deadline_at or perf_counter()
        else:
            recovery_finished_at = recovery_started
        return _SparseScheduleResult(
            initial_timed_out=bool(timed_out_initial),
            initial_latency_ms=max(0.0, (initial_finished_at - initial_started) * 1000),
            initial_completed_at_launch=len(first_done),
            initial_completed_by_deadline=len(completed_initial),
            recovery_batches=tuple(recovery_batches),
            recovery_timed_out=recovery_timed_out,
            recovery_latency_ms=max(0.0, (recovery_finished_at - recovery_started) * 1000),
            recovery_launched_with_initial_pending=bool(first_pending and recovery_batches),
        )

    def _sparse_recovery_batches(
        self,
        normalization: TranscriptNormalizationResult,
        clause_ledger: list[CoverageObligation],
        state: _ExtractionState,
    ) -> list[tuple[TargetSlice, ...]]:
        if self.recovery_mode == "disabled":
            return []
        _mark_clause_coverage(clause_ledger, state.turns)
        pending = [clause for clause in clause_ledger if clause.status == "recovery_pending"]
        for turn_index, fragments in state.composite_fragments.items():
            for fragment in fragments:
                if not any(
                    clause.turn_index == turn_index and _same_source_text(clause.text, fragment) for clause in pending
                ):
                    containing = next(
                        (
                            clause
                            for clause in clause_ledger
                            if clause.turn_index == turn_index and _same_source_text(clause.text, fragment)
                        ),
                        None,
                    )
                    if containing is None:
                        continue
                    local_matches = list(re.finditer(re.escape(fragment), containing.text, re.IGNORECASE))
                    if len(local_matches) == 1:
                        local_start, local_end = local_matches[0].span()
                        start = containing.start + local_start
                        end = containing.start + local_end
                    else:
                        start, end = containing.start, containing.end
                        fragment = containing.text
                    anchors = _source_anchors(
                        fragment,
                        base_start=start,
                        cue=_clinical_cue_kind(fragment, short_answer=False),
                    )
                    target = CoverageObligation(
                        turn_index=turn_index,
                        clause_index=10_000 + len(pending),
                        scope_index=10_000 + len(pending),
                        start=start,
                        end=end,
                        text=fragment,
                        cue=_clinical_cue_kind(fragment, short_answer=False) or "clinical_clause",
                        status="recovery_pending",
                        mandatory=True,
                        anchors=anchors,
                        uncovered_anchors=anchors,
                        initial_complete=True,
                    )
                    pending.append(target)
                    clause_ledger.append(target)
        pending.sort(key=lambda clause: (_recovery_priority(clause.cue), clause.turn_index, clause.clause_index))
        selected_chars = 0
        selected_windows: set[tuple[int, int, int]] = set()
        focus: list[TargetSlice] = []
        for clause in pending:
            windows = _recovery_windows_for_clause(clause)
            selected_for_clause = 0
            for window in windows:
                window_key = (window.source_turn_index, window.start, window.end)
                added_chars = 0 if window_key in selected_windows else len(window.text)
                if len(selected_windows) >= MAX_RECOVERY_CLAUSES and window_key not in selected_windows:
                    continue
                if selected_windows and selected_chars + added_chars > MAX_TARGET_CHARS:
                    continue
                selected_for_clause += 1
                if window_key in selected_windows:
                    continue
                selected_windows.add(window_key)
                selected_chars += added_chars
                focus.append(window)
            clause.recovery_selected = selected_for_clause == len(windows)
        return [tuple(focus)] if focus else []

    async def _run_candidate_batch(
        self,
        normalization: TranscriptNormalizationResult,
        batch: _RequestBatch,
        provider_executor: ProviderBatchExecutor,
        *,
        safety_identifier: str | None,
        purpose: str,
    ) -> _BatchResult:
        request = self._build_request(
            normalization,
            safety_identifier=safety_identifier,
            turn_indices=batch.turn_indices,
            purpose=purpose,
            target_text_by_index=batch.text_by_index(),
            source_turn_index_by_index=batch.source_by_index(),
        )
        return await provider_executor.run(
            request,
            normalization,
            batch,
            failure_severity="critical",
            recovery_result=False,
        )

    async def _run_recovery_batch(
        self,
        normalization: TranscriptNormalizationResult,
        extracted_turns: Sequence[CandidateTurnExtraction],
        focus_slices: Sequence[TargetSlice],
        provider_executor: ProviderBatchExecutor,
        *,
        safety_identifier: str | None,
    ) -> _BatchResult:
        request_batch = self._recovery_request_batch(focus_slices)
        request = self._build_recovery_request(
            normalization,
            extracted_turns,
            request_batch=request_batch,
            safety_identifier=safety_identifier,
        )
        return await provider_executor.run(
            request,
            normalization,
            request_batch,
            failure_severity="warning",
            recovery_result=True,
        )

    @staticmethod
    def _recovery_request_batch(
        focus_slices: Sequence[TargetSlice],
    ) -> _RequestBatch:
        return _RequestBatch(tuple(focus_slices))

    @staticmethod
    def _validate_batch_response(
        response: CandidateEventsLLMOutput,
        expected_indices: Sequence[int],
        *,
        failure_severity: Literal["warning", "critical"],
        recovery_result: bool = False,
    ) -> _BatchResult:
        target_set = set(expected_indices)
        unexpected = [turn.turn_index for turn in response.turns if turn.turn_index not in target_set]
        target_turns = [turn for turn in response.turns if turn.turn_index in target_set]
        atomic_turns: list[CandidateTurnExtraction] = []
        composite_fragments: list[tuple[int, tuple[str, ...]]] = []
        atomicity_issues: list[EventExtractionIssue] = []
        for turn in target_turns:
            retained = []
            unresolved = list(turn.unresolved_quotes)
            for event in turn.events:
                fragments = _composite_evidence_fragments(event.event_type, event.evidence_quote)
                if len(fragments) < 2:
                    retained.append(event)
                    continue
                composite_fragments.append((turn.turn_index, tuple(fragments)))
                atomicity_issues.append(
                    EventExtractionIssue(
                        turn_index=turn.turn_index,
                        raw_quote=event.evidence_quote,
                        issue_type="non_atomic_event",
                        severity="critical" if recovery_result else "warning",
                        message=(
                            "Composite evidence remained after sparse recovery and was kept unresolved."
                            if recovery_result
                            else "Composite evidence was withheld and its exact fragments were queued for recovery."
                        ),
                    )
                )
                if recovery_result:
                    unresolved.append(event.evidence_quote)
            atomic_turns.append(
                CandidateTurnExtraction(
                    turn_index=turn.turn_index,
                    decision="facts" if retained else ("unresolved" if unresolved else "no_fact"),
                    events=retained,
                    unresolved_quotes=list(dict.fromkeys(unresolved)),
                )
            )
        target_turns = atomic_turns
        returned_indices = [turn.turn_index for turn in target_turns]
        returned_set = set(returned_indices)
        expected_position = {turn_index: position for position, turn_index in enumerate(expected_indices)}
        # turn_index is the source identity; array order carries no clinical
        # semantics. Normalize a shuffled response instead of discarding it and
        # spending the shared latency budget on a redundant retry.
        target_turns.sort(key=lambda turn: expected_position[turn.turn_index])

        issues: list[EventExtractionIssue] = list(atomicity_issues)
        if unexpected:
            issues.append(
                EventExtractionIssue(
                    turn_index=unexpected[0],
                    issue_type="unexpected_context_turn_output",
                    severity=failure_severity,
                    message=(
                        "Extraction output included context-only turn record(s); valid target "
                        f"records were retained, unexpected={unexpected}"
                    ),
                )
            )
        failed = frozenset()
        return _BatchResult(
            turns=tuple(target_turns),
            issues=tuple(issues),
            failed=failed,
            covered=frozenset(returned_set),
            composite_fragments=tuple(composite_fragments),
        )

    @staticmethod
    def _failed_call_result(
        error: Exception,
        turn_indices: Sequence[int],
        issue_type: Literal["llm_error", "structured_output_error"],
        *,
        critical: bool = True,
    ) -> _BatchResult:
        issue = EventExtractionIssue(
            issue_type=issue_type,
            severity="critical" if critical else "warning",
            message=_safe_error_message(error, turn_indices),
        )
        return _BatchResult(
            issues=(issue,),
            failed=frozenset(turn_indices) if critical else frozenset(),
        )

    @staticmethod
    def _timeout_result(
        turn_indices: Sequence[int],
        phase: str,
        *,
        critical: bool,
    ) -> _BatchResult:
        issue = EventExtractionIssue(
            turn_index=turn_indices[0] if turn_indices else None,
            issue_type="latency_budget_exceeded",
            severity="critical" if critical else "warning",
            message=(
                f"Clinical-event {phase} exceeded the shared latency budget; omitted turns="
                + ",".join(str(index) for index in turn_indices)
            ),
        )
        return _BatchResult(
            issues=(issue,),
            failed=frozenset(turn_indices) if critical else frozenset(),
        )

    def _observe_phase(self, phase: str, started: float, metadata: dict[str, object]) -> None:
        self._emit_phase(phase, (perf_counter() - started) * 1000, metadata)

    def _emit_phase(self, phase: str, latency_ms: float, metadata: dict[str, object]) -> None:
        if self.phase_observer is None:
            return
        try:
            self.phase_observer(phase, latency_ms, metadata)
        except Exception:
            # Observability must never alter a clinical result or trigger retries.
            return

    def _build_request(
        self,
        normalization: TranscriptNormalizationResult,
        *,
        safety_identifier: str | None = None,
        turn_indices: Sequence[int] | None = None,
        purpose: str = "extraction_initial",
        target_text_by_index: dict[int, str] | None = None,
        source_turn_index_by_index: dict[int, int] | None = None,
    ) -> LLMRequest:
        prompt = get_prompt("clinical_event_extractor", "v5")
        selected_indices = list(range(len(normalization.turns)) if turn_indices is None else turn_indices)
        source_by_index = source_turn_index_by_index or {index: index for index in selected_indices}
        selected_source_indices = [source_by_index[index] for index in selected_indices]
        target_set = set(selected_source_indices)
        context_indices = sorted(
            {
                context_index
                for target_index in selected_source_indices
                for context_index in range(max(0, target_index - 4), target_index)
                if context_index not in target_set
            }
        )
        target_turns = [
            {
                "turn_index": index,
                "speaker": normalization.turns[source_by_index[index]].speaker,
                "text": (target_text_by_index or {}).get(index, normalization.turns[source_by_index[index]].text),
            }
            for index in selected_indices
        ]
        context_turns = [
            (
                f"[antecedent_source={index}; speaker={normalization.turns[index].speaker}] "
                f"{normalization.turns[index].text}"
            )
            for index in context_indices
        ]
        instructions = prompt.template.split("{turns}", 1)[0].rstrip()
        return LLMRequest(
            instructions=instructions,
            user_content=json.dumps(
                {
                    "target_turn_indices": selected_indices,
                    "target_turns": target_turns,
                    "context_turns": context_turns,
                },
                ensure_ascii=False,
            ),
            purpose=purpose,
            stage="extraction",
            safety_identifier=safety_identifier,
            max_completion_tokens=_completion_budget(
                sum(_estimated_clause_count(turn["text"]) for turn in target_turns),
                minimal_contract=True,
            ),
        )

    def _sparse_request_specs(
        self,
        normalization: TranscriptNormalizationResult,
        target_indices: Sequence[int],
        clause_ledger: Sequence[CoverageObligation],
    ) -> list[_RequestBatch]:
        """Pack exact source slices and give each target an opaque request-local id."""

        target_set = set(target_indices)
        source_slices: list[TargetSlice] = []
        seen: set[tuple[int, int, int]] = set()
        for atom in clause_ledger:
            key = (atom.turn_index, atom.start, atom.end)
            if atom.turn_index not in target_set or atom.status == "non_obligation" or key in seen:
                continue
            seen.add(key)
            for start, end, text in _split_target_span(
                normalization.turns[atom.turn_index].text,
                atom.start,
                atom.end,
                MAX_TARGET_CHARS,
            ):
                source_slices.append(TargetSlice(atom.turn_index, start, end, text))
        return self._pack_sparse_source_slices(
            source_slices,
            turn_limit=min(self.batch_turn_limit, MAX_TARGET_TURNS),
        )

    @staticmethod
    def _pack_sparse_source_slices(
        targets: Sequence[TargetSlice],
        *,
        turn_limit: int,
    ) -> list[_RequestBatch]:
        """Pack several slices from one source turn without duplicate provider ids."""

        batches: list[_RequestBatch] = []
        current: list[TargetSlice] = []
        current_chars = 0
        current_clauses = 0

        def flush() -> None:
            nonlocal current, current_chars, current_clauses
            if not current:
                return
            batches.append(_RequestBatch(tuple(current)))
            current = []
            current_chars = 0
            current_clauses = 0

        for target in targets:
            chars = len(target.text)
            clauses = _estimated_clause_count(target.text)
            if current and (
                len(current) >= turn_limit
                or current_chars + chars > MAX_TARGET_CHARS
                or current_clauses + clauses > MAX_ESTIMATED_CLAUSES
            ):
                flush()
            current.append(target)
            current_chars += chars
            current_clauses += clauses
        flush()
        return batches

    @staticmethod
    def _initial_targets(
        normalization: TranscriptNormalizationResult,
    ) -> tuple[list[int], list[CandidateTurnExtraction]]:
        """Select broad assertions; vocabulary regexes must not decide model visibility."""

        targets: list[int] = []
        code_owned: list[CandidateTurnExtraction] = []
        for index, turn in enumerate(normalization.turns):
            text = turn.text.strip()
            short_answer_turn = _code_owned_short_answer_turn(normalization, index)
            if short_answer_turn is not None:
                code_owned.append(short_answer_turn)
                continue
            patient_short_answer = _is_clinical_short_answer(normalization, index)
            pure_doctor_question = turn.speaker == "doctor" and _is_pure_question(text)
            no_fact = not patient_short_answer and (
                SOCIAL_OR_ADMIN_RE.fullmatch(text) is not None
                or pure_doctor_question
                or NON_ASSERTIVE_CLINICAL_RE.search(text) is not None
                or not text
            )
            if no_fact:
                code_owned.append(CandidateTurnExtraction(turn_index=index, decision="no_fact", events=[]))
            else:
                targets.append(index)
        return targets, code_owned

    def _build_recovery_request(
        self,
        normalization: TranscriptNormalizationResult,
        extracted_turns: Sequence[CandidateTurnExtraction],
        *,
        request_batch: _RequestBatch,
        safety_identifier: str | None,
        purpose: str = "extraction_recovery",
    ) -> LLMRequest:
        request_indices = list(request_batch.turn_indices)
        target_text_by_index = request_batch.text_by_index()
        source_by_index = request_batch.source_by_index()
        base = self._build_request(
            normalization,
            safety_identifier=safety_identifier,
            turn_indices=request_indices,
            purpose=purpose,
            target_text_by_index=target_text_by_index,
            source_turn_index_by_index=source_by_index,
        )
        merged_turns = {turn.turn_index: turn for turn in _merge_batch_turns(extracted_turns)}
        payload = json.loads(base.user_content)
        recovery_clauses = {str(index): [request_batch.text_by_index()[index]] for index in request_batch.turn_indices}
        recovery_focus = {
            str(index): [
                _clinical_cue_kind(request_batch.text_by_index()[index], short_answer=False) or "clinical_clause"
            ]
            for index in request_batch.turn_indices
        }
        existing = {
            index: [
                event.evidence_quote
                for event in merged_turns.get(
                    source_by_index[index],
                    CandidateTurnExtraction(turn_index=source_by_index[index]),
                ).events
            ]
            for index in request_batch.turn_indices
        }
        payload.update(
            {
                "recovery_mode": True,
                "recovery_focus_by_turn": recovery_focus,
                "already_extracted_evidence_quotes": existing,
                "recovery_clauses_by_turn": recovery_clauses,
            }
        )
        return replace(base, user_content=json.dumps(payload, ensure_ascii=False))


class ClinicalEventExtractor:
    """Stable public facade dispatching to the sole supported V5 contract."""

    def __init__(self, *args, **kwargs):
        self._implementation = SparseV5Extractor(*args, **kwargs)

    async def extract(
        self,
        transcript: str,
        normalization: TranscriptNormalizationResult | None = None,
        safety_identifier: str | None = None,
    ) -> ClinicalEventsOutput:
        return await self._implementation.extract(
            transcript,
            normalization=normalization,
            safety_identifier=safety_identifier,
        )


async def extract_clinical_events(
    transcript: str,
    normalization: TranscriptNormalizationResult | None = None,
    gateway: StructuredEventLLM | None = None,
) -> ClinicalEventsOutput:
    return await ClinicalEventExtractor(gateway=gateway).extract(
        transcript,
        normalization=normalization,
    )


__all__ = [
    "ClinicalEventExtractor",
    "CoverageObligation",
    "ProviderBatchExecutor",
    "SparseV5Extractor",
    "StructuredEventLLM",
    "TargetSlice",
    "extract_clinical_events",
]
