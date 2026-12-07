"""Build immutable, audio-addressable utterances from attributed words."""

from __future__ import annotations

import re

from src.config import get_settings
from src.stt.contracts import AttributedUtterance, AttributedWord

_SENTENCE_END = re.compile(r"[.!?…][\"')\]]*$")
_NO_SPACE_BEFORE = re.compile(r"\s+([,.;:!?%)\]}])")
_NO_SPACE_AFTER = re.compile(r"([([{])\s+")


def build_utterances(words: tuple[AttributedWord, ...]) -> tuple[AttributedUtterance, ...]:
    if not words:
        return ()
    pause_ms = get_settings().stt_utterance_pause_ms
    groups: list[list[AttributedWord]] = []
    current: list[AttributedWord] = []
    for item in words:
        speaker = _single_speaker(item)
        previous = current[-1] if current else None
        boundary = bool(
            previous
            and (
                _single_speaker(previous) != speaker
                or item.word.start_ms - previous.word.end_ms > pause_ms
                or _SENTENCE_END.search(previous.word.text)
                or previous.attribution_status != item.attribution_status
            )
        )
        if boundary:
            groups.append(current)
            current = []
        current.append(item)
    if current:
        groups.append(current)

    utterances: list[AttributedUtterance] = []
    for index, group in enumerate(groups):
        speakers = tuple(dict.fromkeys(speaker for item in group for speaker in item.speaker_cluster_ids))
        statuses = {item.attribution_status for item in group}
        status = "attributed" if statuses == {"attributed"} and len(speakers) == 1 else _group_status(statuses)
        utterances.append(
            AttributedUtterance(
                utterance_id=f"utt-{index:07d}",
                word_ids=tuple(item.word.word_id for item in group),
                text=_join_tokens([item.word.text for item in group]),
                start_ms=group[0].word.start_ms,
                end_ms=group[-1].word.end_ms,
                speaker_cluster_id=speakers[0] if len(speakers) == 1 else None,
                attribution_status=status,
            )
        )
    return tuple(utterances)


def _single_speaker(item: AttributedWord) -> str | None:
    return item.speaker_cluster_ids[0] if len(item.speaker_cluster_ids) == 1 else None


def _group_status(statuses: set[str]) -> str:
    for candidate in ("overlap", "ambiguous", "unknown"):
        if candidate in statuses:
            return candidate
    return "ambiguous"


def _join_tokens(tokens: list[str]) -> str:
    text = " ".join(token.strip() for token in tokens if token.strip())
    return _NO_SPACE_AFTER.sub(r"\1", _NO_SPACE_BEFORE.sub(r"\1", text)).strip()
