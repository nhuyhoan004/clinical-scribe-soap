"""Deterministic speaker attribution for timestamped ASR words."""

from __future__ import annotations

from src.stt.contracts import AsrWord, AttributedWord, SpeakerSpan


def attribute_provider_speakers(
    words: tuple[AsrWord, ...],
) -> tuple[tuple[AttributedWord, ...], tuple[SpeakerSpan, ...]]:
    """Use Gemini's word-level speaker labels as the diarization source.

    Provider labels are normalized by first appearance so no provider-owned
    identifier leaks into the stable transcript contract. Words without a
    label remain explicitly unknown rather than borrowing a nearby voice.
    """

    label_map: dict[str, str] = {}
    attributed: list[AttributedWord] = []
    for word in words:
        provider_label = (word.provider_speaker_id or "").strip()
        if not provider_label:
            attributed.append(AttributedWord(word=word, attribution_status="unknown"))
            continue
        speaker_id = label_map.setdefault(provider_label, f"spk_{len(label_map)}")
        attributed.append(
            AttributedWord(
                word=word,
                speaker_cluster_ids=(speaker_id,),
                attribution_status="attributed",
            )
        )

    spans: list[SpeakerSpan] = []
    current_speaker: str | None = None
    current_start = 0
    current_end = 0
    for item in attributed:
        speaker = item.speaker_cluster_ids[0] if len(item.speaker_cluster_ids) == 1 else None
        if speaker is None:
            if current_speaker is not None:
                spans.append(
                    SpeakerSpan(
                        span_id=f"provider-span-{len(spans):07d}",
                        start_ms=current_start,
                        end_ms=current_end,
                        speaker_cluster_id=current_speaker,
                    )
                )
                current_speaker = None
            continue
        if speaker == current_speaker:
            current_end = item.word.end_ms
            continue
        if current_speaker is not None:
            spans.append(
                SpeakerSpan(
                    span_id=f"provider-span-{len(spans):07d}",
                    start_ms=current_start,
                    end_ms=current_end,
                    speaker_cluster_id=current_speaker,
                )
            )
        current_speaker = speaker
        current_start = item.word.start_ms
        current_end = item.word.end_ms
    if current_speaker is not None:
        spans.append(
            SpeakerSpan(
                span_id=f"provider-span-{len(spans):07d}",
                start_ms=current_start,
                end_ms=current_end,
                speaker_cluster_id=current_speaker,
            )
        )
    return tuple(attributed), tuple(spans)
