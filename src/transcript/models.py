from typing import Literal

from pydantic import BaseModel, Field, model_validator

Speaker = Literal["doctor", "patient"]


class OffsetMapSegment(BaseModel):
    normalized_start: int = Field(ge=0)
    normalized_end: int = Field(ge=0)
    original_start: int = Field(ge=0)
    original_end: int = Field(ge=0)
    exact: bool = Field(description="True when offsets inside this segment can be translated character by character.")

    @model_validator(mode="after")
    def _validate_ranges(self) -> "OffsetMapSegment":
        if self.normalized_end <= self.normalized_start:
            raise ValueError("normalized_end must be greater than normalized_start")
        if self.original_end < self.original_start:
            raise ValueError("original_end must be greater than or equal to original_start")
        if self.exact and (self.normalized_end - self.normalized_start != self.original_end - self.original_start):
            raise ValueError("exact offset segments must have equal normalized and original lengths")
        return self


class SpeakerTurn(BaseModel):
    speaker: Speaker
    text: str
    normalized_start: int = Field(ge=0, description="Start of turn content in normalized_text.")
    normalized_end: int = Field(ge=0, description="Exclusive end of turn content in normalized_text.")
    original_start: int = Field(ge=0, description="Start of turn content in original_text.")
    original_end: int = Field(ge=0, description="Exclusive end of turn content in original_text.")


class TranscriptNormalizationResult(BaseModel):
    original_text: str
    normalized_text: str
    turns: list[SpeakerTurn] = Field(default_factory=list)
    offset_map: list[OffsetMapSegment] = Field(
        default_factory=list,
        description="Segments for translating normalized half-open spans back to original_text.",
    )
    speaker_labels_inferred: bool = Field(
        default=False,
        description=(
            "True khi nhãn người nói do máy suy ra từ nội dung chứ không có sẵn trong bản ghi. "
            "Giao diện phải nói rõ điều này cho bác sĩ."
        ),
    )

    def map_span_to_original(self, start: int, end: int) -> tuple[int, int]:
        """Translate a normalized [start, end) span to a highlightable original span."""
        if start < 0 or end < start or end > len(self.normalized_text):
            raise ValueError("normalized span is outside normalized_text")
        if not self.offset_map:
            return (0, 0)
        if start == end:
            return (self._map_boundary(start), self._map_boundary(end))

        mapped: list[tuple[int, int]] = []
        for segment in self.offset_map:
            overlap_start = max(start, segment.normalized_start)
            overlap_end = min(end, segment.normalized_end)
            if overlap_start >= overlap_end:
                continue
            if segment.exact:
                mapped.append(
                    (
                        segment.original_start + overlap_start - segment.normalized_start,
                        segment.original_start + overlap_end - segment.normalized_start,
                    )
                )
            else:
                mapped.append((segment.original_start, segment.original_end))

        if not mapped:
            boundary = self._map_boundary(start)
            return (boundary, boundary)
        return (mapped[0][0], mapped[-1][1])

    def original_text_for_span(self, start: int, end: int) -> str:
        original_start, original_end = self.map_span_to_original(start, end)
        return self.original_text[original_start:original_end]

    def _map_boundary(self, position: int) -> int:
        if position <= self.offset_map[0].normalized_start:
            return self.offset_map[0].original_start
        for segment in self.offset_map:
            if segment.normalized_start <= position <= segment.normalized_end:
                if segment.exact:
                    return segment.original_start + position - segment.normalized_start
                if position == segment.normalized_start:
                    return segment.original_start
                return segment.original_end
        return self.offset_map[-1].original_end
