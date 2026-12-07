from collections.abc import Callable

from src.config import get_settings
from src.transcript import (
    TranscriptLanguageValidation,
    TranscriptNormalizationResult,
    normalize_transcript,
    validate_vietnamese_transcript,
)
from src.workflow.state import ClinicalNoteState, initialize_workflow_state


def _normalization_from_state(state: ClinicalNoteState) -> TranscriptNormalizationResult:
    transcript = state.get("transcript", "")
    existing = state.get("normalization")
    if isinstance(existing, TranscriptNormalizationResult) and existing.original_text == transcript:
        return existing
    if isinstance(existing, dict):
        parsed = TranscriptNormalizationResult.model_validate(existing)
        if parsed.original_text == transcript:
            return parsed
    config_path = get_settings().transcript_normalization_config_path
    return normalize_transcript(transcript, config_path=config_path)


async def normalize_transcript_node(
    state: ClinicalNoteState,
    *,
    language_validator: Callable[[str], TranscriptLanguageValidation] = validate_vietnamese_transcript,
) -> dict:
    normalization = _normalization_from_state(state)
    language_text = "\n".join(turn.text for turn in normalization.turns)
    language_validation = language_validator(language_text)
    # This node re-initializes the canonical state, so every caller-supplied
    # value has to be carried across explicitly or it silently reverts to its
    # default here — which is invisible until a downstream node reads it.
    initialized = initialize_workflow_state(
        state.get("transcript", ""),
        state.get("workflow_run_id"),
        safety_identifier=state.get("safety_identifier"),
        soap_context=state.get("soap_context"),
        review_profile=state.get("review_profile"),
    )
    patch = {
        **initialized,
        "normalized_text": normalization.normalized_text,
        "normalization": normalization,
        "language_validation": language_validation,
    }
    for key in (
        "clarification_round",
        "max_clarification_rounds",
        "clarification_history",
        "actionable_review_round",
        "max_actionable_review_rounds",
        "actionable_review_history",
        "resolved_actionable_review_keys",
    ):
        if key in state:
            patch[key] = state[key]
    if not language_validation.supported:
        patch.update(
            workflow_status="unsupported_language",
            errors=[language_validation.reason],
        )
    else:
        patch["workflow_status"] = "processing"
    return patch


__all__ = ["_normalization_from_state", "normalize_transcript_node"]
