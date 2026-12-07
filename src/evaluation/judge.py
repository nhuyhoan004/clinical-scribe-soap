"""Run the SOAP LLM-as-judge tasks against a configured judge model.

Two guardrails matter more than the prompts themselves:

*Never judge with the generating model.*  ``config/llm.yaml`` pins the extraction
step -- whose ``clinical_events`` are what gets judged -- to ``gpt-4o-mini``;
scoring that output with the same model measures self-preference as much as
quality.  :func:`build_judge_gateway` therefore takes
an explicit provider/model and refuses to silently fall back to another one --
a report that cannot name the model that produced it is not auditable.

*Never trust an unverified quote.*  Every "supported" verdict must cite the
transcript verbatim, and :func:`_verify_quote` checks that the citation actually
occurs there.  A verdict backed by a fabricated quote is recorded with
``evidence_verified=False`` and reported separately rather than counted as
support.
"""

from __future__ import annotations

import asyncio
import json
import logging
import unicodedata
from collections import Counter
from collections.abc import Sequence
from time import perf_counter
from typing import TypeVar

from src.evaluation.artifacts import JudgeCase, JudgedStatement
from src.evaluation.config import JudgeSuiteConfig
from src.evaluation.mismatches import Mismatch
from src.evaluation.models import (
    FactVerdict,
    HallucinationJudgeOutput,
    HallucinationRecord,
    JudgeModel,
    SeverityJudgement,
    SeverityJudgeOutput,
    SeverityRecord,
)
from src.evaluation.prompts import get_judge_prompt
from src.llm.base import LLMProviderError
from src.llm.factory import get_llm_provider
from src.llm.gateway import LLMGateway
from src.llm.request import LLMRequest

DEFAULT_HALLUCINATION_BATCH = 20
DEFAULT_SEVERITY_BATCH = 15
DEFAULT_JUDGE_TIMEOUT_SECONDS = 120.0
# One verdict object is roughly 60 output tokens; leave headroom for long quotes.
_TOKENS_PER_VERDICT = 220
_TOKENS_PER_JUDGEMENT = 180

T = TypeVar("T")

logger = logging.getLogger(__name__)


def build_judge_gateway(
    judge: JudgeModel,
    *,
    timeout_seconds: float = DEFAULT_JUDGE_TIMEOUT_SECONDS,
    retries: int = 1,
) -> LLMGateway:
    """Build a gateway pinned to one judge model, with fallback disabled."""

    return LLMGateway(
        provider=get_llm_provider(provider=judge.provider, model=judge.model),
        retries=retries,
        timeout_seconds=timeout_seconds,
        allow_fallback_provider=False,
    )


def _normalize(text: str) -> str:
    """Fold a quote for comparison without changing what it asserts.

    Only Unicode form, case and whitespace are normalized.  Punctuation and
    negation words are left intact, because a quote that differs from the
    transcript in either of those is not the same claim.
    """

    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _verify_quote(quote: str | None, transcript: str) -> bool:
    if not quote or not quote.strip():
        return False
    return _normalize(quote) in _normalize(transcript)


def _batches(items: Sequence[T], size: int) -> list[Sequence[T]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


class SOAPJudge:
    """Advisory judge over predicted clinical events and detected mismatches."""

    def __init__(
        self,
        judge: JudgeModel,
        *,
        gateway: LLMGateway | None = None,
        hallucination_batch_size: int = DEFAULT_HALLUCINATION_BATCH,
        severity_batch_size: int = DEFAULT_SEVERITY_BATCH,
        max_concurrency: int = 4,
    ):
        self.judge = judge
        self.gateway = gateway or build_judge_gateway(judge)
        self.hallucination_batch_size = hallucination_batch_size
        self.severity_batch_size = severity_batch_size
        self._semaphore = asyncio.Semaphore(max_concurrency)

    @classmethod
    def from_config(cls, config: JudgeSuiteConfig, judge: JudgeModel) -> SOAPJudge:
        """Build one judge of a suite, wired to the committed configuration."""

        return cls(
            judge,
            gateway=build_judge_gateway(
                judge,
                timeout_seconds=config.timeout_seconds,
                retries=config.retries,
            ),
            hallucination_batch_size=config.hallucination_batch_size,
            severity_batch_size=config.severity_batch_size,
            max_concurrency=config.max_concurrency,
        )

    # -- Task A ------------------------------------------------------------

    async def judge_hallucinations(self, cases: Sequence[JudgeCase]) -> list[HallucinationRecord]:
        """Judge every case concurrently, reporting each one as it lands.

        Cases finish out of order, so the counter tracks completions rather than
        position.  Each line carries the per-case verdict split and the count of
        citations that failed verification, because a judge that fabricates
        quotes shows up in that number from the very first case -- waiting for
        the final report to discover it wastes the whole run.
        """

        total = len(cases)
        completed = 0

        async def judge_one(case: JudgeCase) -> list[HallucinationRecord]:
            nonlocal completed
            started = perf_counter()
            records = await self._judge_case(case)
            completed += 1
            judged = [record for record in records if record.status == "judged"]
            unverified = sum(
                1
                for record in judged
                if record.verdict in {"supported", "contradicted"} and not record.evidence_verified
            )
            counts = Counter(record.verdict for record in judged)
            logger.info(
                "task A [%d/%d] %s: %d statements | supported=%d contradicted=%d unverifiable=%d "
                "| evidence unverified=%d | missing=%d | %.1fs",
                completed,
                total,
                case.case_id,
                len(records),
                counts["supported"],
                counts["contradicted"],
                counts["unverifiable"],
                unverified,
                len(records) - len(judged),
                perf_counter() - started,
            )
            return records

        results = await asyncio.gather(*(judge_one(case) for case in cases))
        return [record for case_records in results for record in case_records]

    async def _judge_case(self, case: JudgeCase) -> list[HallucinationRecord]:
        batches = _batches(case.statements, self.hallucination_batch_size)
        outputs = await asyncio.gather(*(self._hallucination_batch(case, batch) for batch in batches))
        records: list[HallucinationRecord] = []
        for batch, verdicts in zip(batches, outputs, strict=True):
            by_fact_id = {verdict.fact_id: verdict for verdict in verdicts}
            for statement in batch:
                verdict = by_fact_id.get(statement.fact_id)
                if verdict is None:
                    records.append(
                        HallucinationRecord(
                            case_id=case.case_id,
                            fact_id=statement.fact_id,
                            statement=statement.statement,
                            verdict="unverifiable",
                            evidence_quote=None,
                            evidence_verified=False,
                            confidence="low",
                            status="missing_response",
                        )
                    )
                    continue
                records.append(
                    HallucinationRecord(
                        case_id=case.case_id,
                        fact_id=statement.fact_id,
                        statement=statement.statement,
                        verdict=verdict.verdict,
                        evidence_quote=verdict.evidence_quote,
                        evidence_verified=_verify_quote(verdict.evidence_quote, case.transcript),
                        confidence=verdict.confidence,
                        status="judged",
                    )
                )
        return records

    async def _hallucination_batch(self, case: JudgeCase, batch: Sequence[JudgedStatement]) -> list[FactVerdict]:
        prompt = get_judge_prompt("hallucination_judge", "v1")
        payload = {
            "case_id": case.case_id,
            "transcript": case.transcript,
            "statements": [
                {
                    "fact_id": statement.fact_id,
                    "event_type": statement.event_type,
                    "statement": statement.statement,
                }
                for statement in batch
            ],
        }
        request = LLMRequest(
            instructions=prompt.template,
            user_content=json.dumps(payload, ensure_ascii=False),
            purpose="soap_hallucination_judge",
            stage="evaluation",
            max_completion_tokens=len(batch) * _TOKENS_PER_VERDICT,
        )
        async with self._semaphore:
            try:
                output = await self.gateway.structured(request, HallucinationJudgeOutput)
            except LLMProviderError as error:
                logger.warning(
                    "hallucination batch failed: case=%s statements=%d judge=%s: %s",
                    case.case_id,
                    len(batch),
                    self.judge.model,
                    error,
                )
                return []
        logger.debug("hallucination batch judged: case=%s statements=%d", case.case_id, len(batch))
        return output.verdicts

    # -- Task B ------------------------------------------------------------

    async def judge_severity(self, mismatches: Sequence[Mismatch]) -> list[SeverityRecord]:
        """Judge mismatches in batches, reporting progress as each batch lands.

        Batches span cases -- a case contributes as many mismatches as it has --
        so progress is counted in batches rather than cases.  The case span of
        each batch is logged so a batch that fails can still be traced back to
        the encounters it covered.
        """

        batches = _batches(mismatches, self.severity_batch_size)
        total = len(batches)
        completed = 0

        async def judge_batch(batch: Sequence[Mismatch]) -> list[SeverityJudgement]:
            nonlocal completed
            started = perf_counter()
            judgements = await self._severity_batch(batch)
            completed += 1
            case_ids = sorted({mismatch.case_id for mismatch in batch})
            span = case_ids[0] if len(case_ids) == 1 else f"{case_ids[0]}..{case_ids[-1]}"
            counts = Counter(judgement.severity for judgement in judgements)
            logger.info(
                "task B [%d/%d] %s (%d cases): %d mismatches | critical=%d moderate=%d minor=%d | missing=%d | %.1fs",
                completed,
                total,
                span,
                len(case_ids),
                len(batch),
                counts["critical"],
                counts["moderate"],
                counts["minor"],
                len(batch) - len(judgements),
                perf_counter() - started,
            )
            return judgements

        outputs = await asyncio.gather(*(judge_batch(batch) for batch in batches))
        records: list[SeverityRecord] = []
        for batch, judgements in zip(batches, outputs, strict=True):
            by_id = {judgement.mismatch_id: judgement for judgement in judgements}
            for mismatch in batch:
                judgement = by_id.get(mismatch.mismatch_id)
                records.append(
                    SeverityRecord(
                        case_id=mismatch.case_id,
                        mismatch_id=mismatch.mismatch_id,
                        mismatch_type=mismatch.mismatch_type,
                        gold_statement=mismatch.gold_statement,
                        predicted_statement=mismatch.predicted_statement,
                        severity=judgement.severity if judgement else None,
                        rationale=judgement.rationale if judgement else "",
                        status="judged" if judgement else "missing_response",
                    )
                )
        return records

    async def _severity_batch(self, batch: Sequence[Mismatch]) -> list[SeverityJudgement]:
        prompt = get_judge_prompt("clinical_severity_judge", "v1")
        payload = {
            "mismatches": [
                {
                    "mismatch_id": mismatch.mismatch_id,
                    "mismatch_type": mismatch.mismatch_type,
                    "gold_statement": mismatch.gold_statement,
                    "predicted_statement": mismatch.predicted_statement,
                    "detail": mismatch.detail,
                }
                for mismatch in batch
            ]
        }
        request = LLMRequest(
            instructions=prompt.template,
            user_content=json.dumps(payload, ensure_ascii=False),
            purpose="soap_severity_judge",
            stage="evaluation",
            max_completion_tokens=len(batch) * _TOKENS_PER_JUDGEMENT,
        )
        async with self._semaphore:
            try:
                output = await self.gateway.structured(request, SeverityJudgeOutput)
            except LLMProviderError as error:
                logger.warning(
                    "severity batch failed: mismatches=%d judge=%s: %s",
                    len(batch),
                    self.judge.model,
                    error,
                )
                return []
        logger.debug("severity batch judged: mismatches=%d", len(batch))
        return output.judgements
