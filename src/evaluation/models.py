"""Schemas for the SOAP LLM-as-judge suite.

The judge is an *advisory diagnostic layer*.  It never replaces
``benchmarks.metrics.fact_gold``, whose report states explicitly that no
model-as-judge participates in the release gate.  Two things the deterministic
evaluator structurally cannot measure live here instead:

``hallucination``
    Whether a predicted clinical event is supported by the **transcript**.
    ``fact_gold`` matches against the ACI *reference note*, so an unmatched
    prediction is not evidence of a hallucination.

``severity``
    How clinically dangerous an already-detected mismatch is.  The judge never
    decides *whether* a mismatch exists; that verdict stays deterministic.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

HallucinationVerdict = Literal["supported", "contradicted", "unverifiable"]
SeverityLabel = Literal["critical", "moderate", "minor"]
Confidence = Literal["high", "medium", "low"]
MismatchType = Literal[
    "unmatched_prediction",
    "gold_omission",
    "wrong_polarity",
    "wrong_temporal_status",
    "wrong_documentation_context",
    "wrong_verification_status",
    "wrong_qualifiers",
]


@dataclass(frozen=True, slots=True)
class JudgeModel:
    """The exact model behind a verdict.

    Carried into every metric block, not just the report header: a rate someone
    copies out of the report is meaningless unless it still says which model
    produced it.
    """

    provider: str
    model: str

    def as_dict(self) -> dict[str, str]:
        return {"provider": self.provider, "model": self.model}


class _JudgeModel(BaseModel):
    """Strict contract shared by every judge payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --------------------------------------------------------------------------
# Task A - transcript-grounded hallucination check
# --------------------------------------------------------------------------


class FactVerdict(_JudgeModel):
    """One judged statement, as returned by the model."""

    fact_id: str = Field(min_length=1)
    verdict: HallucinationVerdict
    evidence_quote: str | None
    confidence: Confidence


class HallucinationJudgeOutput(_JudgeModel):
    verdicts: list[FactVerdict]


class HallucinationRecord(_JudgeModel):
    """A verdict after deterministic post-verification.

    ``evidence_verified`` is computed by us, not by the model: a "supported"
    verdict whose quote does not occur in the transcript is not usable evidence,
    so it is counted separately instead of being trusted.
    """

    case_id: str
    fact_id: str
    statement: str
    verdict: HallucinationVerdict
    evidence_quote: str | None
    evidence_verified: bool
    confidence: Confidence
    status: Literal["judged", "missing_response"]


# --------------------------------------------------------------------------
# Task B - severity of an already-detected mismatch
# --------------------------------------------------------------------------


class SeverityJudgement(_JudgeModel):
    """One severity label, as returned by the model."""

    mismatch_id: str = Field(min_length=1)
    severity: SeverityLabel
    rationale: str


class SeverityJudgeOutput(_JudgeModel):
    judgements: list[SeverityJudgement]


class SeverityRecord(_JudgeModel):
    case_id: str
    mismatch_id: str
    mismatch_type: MismatchType
    gold_statement: str | None
    predicted_statement: str | None
    severity: SeverityLabel | None
    rationale: str
    status: Literal["judged", "missing_response"]
