from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from src.transcript.models import OffsetMapSegment, Speaker, SpeakerTurn, TranscriptNormalizationResult

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "transcript_normalization.yaml"
CONFIG_PATH_ENV = "TRANSCRIPT_NORMALIZATION_CONFIG_PATH"


@dataclass(frozen=True)
class _SourceChar:
    start: int
    end: int
    exact: bool


@dataclass(frozen=True)
class _SpeakerConfig:
    speaker: Speaker
    canonical: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class _AbbreviationConfig:
    source: str
    target: str
    case_sensitive: bool
    requires_numeric_value: bool


@dataclass(frozen=True)
class _CueConfig:
    """Một dấu hiệu nhận ra người nói.

    `at_start` chỉ tính khi cụm đứng đầu lượt và đứng một mình; `requires_number`
    chỉ tính khi ngay sau cụm là con số. Xem `config/transcript_normalization.yaml`
    để biết vì sao cần hai điều kiện đó.
    """

    phrase: str
    weight: int
    at_start: bool
    requires_number: bool


@dataclass(frozen=True)
class _SpeakerDetectionConfig:
    min_utterances: int
    question_weight: int
    address_terms: tuple[str, ...]
    doctor_cues: tuple[_CueConfig, ...]
    patient_cues: tuple[_CueConfig, ...]


@dataclass(frozen=True)
class _NormalizationConfig:
    speakers: tuple[_SpeakerConfig, ...]
    abbreviations: tuple[_AbbreviationConfig, ...]
    # None = không bật nhận diện; bản ghi thiếu nhãn sẽ giữ nguyên như trước.
    speaker_detection: _SpeakerDetectionConfig | None


class _MappedText:
    def __init__(self, text: str, sources: list[_SourceChar] | None = None):
        self.text = text
        self.sources = sources or [_SourceChar(index, index + 1, True) for index in range(len(text))]

    def replace(self, pattern: re.Pattern[str], replacement: str | Callable[[re.Match[str]], str]) -> None:
        text_parts: list[str] = []
        source_parts: list[_SourceChar] = []
        cursor = 0

        for match in pattern.finditer(self.text):
            text_parts.append(self.text[cursor : match.start()])
            source_parts.extend(self.sources[cursor : match.start()])

            value = replacement(match) if callable(replacement) else replacement
            matched = match.group(0)
            if value == matched:
                text_parts.append(matched)
                source_parts.extend(self.sources[match.start() : match.end()])
            else:
                source_start, source_end = self._source_range(match.start(), match.end())
                text_parts.append(value)
                source_parts.extend(_SourceChar(source_start, source_end, False) for _ in value)
            cursor = match.end()

        if cursor == 0:
            return
        text_parts.append(self.text[cursor:])
        source_parts.extend(self.sources[cursor:])
        self.text = "".join(text_parts)
        self.sources = source_parts

    def splice(self, edits: list[tuple[int, int, str]]) -> None:
        """Thay từng đoạn [start, end) bằng `value`; `edits` rời nhau, tăng dần.

        `start == end` nghĩa là chèn thêm. Ký tự mới không có nguồn trong bản gốc
        nên mang khoảng nguồn thu về một điểm và `exact=False` — nhãn người nói là
        suy luận của máy, không phải chữ ai đó đã gõ, và offset map phải nói đúng
        điều đó để BL-021/BL-051 không trỏ nhầm.

        Không dùng `replace()` cho việc này: chèn ở vị trí 0 là một match rộng 0 ký
        tự, mà `replace()` lại coi `cursor == 0` là "không có gì thay đổi" và bỏ
        toàn bộ kết quả.
        """
        if not edits:
            return

        text_parts: list[str] = []
        source_parts: list[_SourceChar] = []
        cursor = 0

        for start, end, value in edits:
            text_parts.append(self.text[cursor:start])
            source_parts.extend(self.sources[cursor:start])
            source_start, source_end = self._source_range(start, end)
            text_parts.append(value)
            source_parts.extend(_SourceChar(source_start, source_end, False) for _ in value)
            cursor = end

        text_parts.append(self.text[cursor:])
        source_parts.extend(self.sources[cursor:])
        self.text = "".join(text_parts)
        self.sources = source_parts

    def strip(self) -> None:
        start = 0
        end = len(self.text)
        while start < end and self.text[start].isspace():
            start += 1
        while end > start and self.text[end - 1].isspace():
            end -= 1
        self.text = self.text[start:end]
        self.sources = self.sources[start:end]

    def source_range(self, start: int, end: int) -> tuple[int, int]:
        return self._source_range(start, end)

    def _source_range(self, start: int, end: int) -> tuple[int, int]:
        if start < end and self.sources:
            return (self.sources[start].start, self.sources[end - 1].end)
        if start > 0 and self.sources:
            boundary = self.sources[start - 1].end
            return (boundary, boundary)
        if self.sources:
            return (self.sources[0].start, self.sources[0].start)
        return (0, 0)


class TranscriptNormalizer:
    """Normalize Vietnamese clinical transcripts while retaining source offsets."""

    def __init__(self, config_path: str | Path | None = None):
        configured_path = config_path or os.getenv(CONFIG_PATH_ENV) or DEFAULT_CONFIG_PATH
        self.config_path = Path(configured_path)

    def normalize(self, original_text: str, *, infer_speaker_labels: bool = True) -> TranscriptNormalizationResult:
        if not isinstance(original_text, str):
            raise TypeError("original_text must be a string")

        config = _load_config(self.config_path)
        mapped = _MappedText(original_text)
        self._decode_safe_entities(mapped)
        self._normalize_whitespace(mapped)
        self._normalize_speaker_labels(mapped, config)
        self._expand_abbreviations(mapped, config)
        self._normalize_units(mapped)
        # Sau khi viết tắt và đơn vị đã được mở rộng: dấu hiệu nhận người nói viết
        # theo dạng chuẩn ("huyết áp 130", không phải "HA 130") nên chỉ cần một
        # danh sách, không phải liệt kê mọi biến thể viết tắt.
        inferred = self._infer_speaker_labels(mapped, config) if infer_speaker_labels else False
        mapped.strip()

        offset_map = _build_offset_map(mapped.sources)
        turns = self._split_turns(mapped, config)
        return TranscriptNormalizationResult(
            original_text=original_text,
            normalized_text=mapped.text,
            turns=turns,
            offset_map=offset_map,
            speaker_labels_inferred=inferred,
        )

    @staticmethod
    def _decode_safe_entities(mapped: _MappedText) -> None:
        """Decode only layout entities while preserving their raw source range."""

        mapped.replace(re.compile(r"&#(?:x0*d|0*13);", re.IGNORECASE), "\n")
        mapped.replace(re.compile(r"&#(?:x0*a|0*10);", re.IGNORECASE), "\n")
        mapped.replace(re.compile(r"&nbsp;", re.IGNORECASE), " ")

    @staticmethod
    def _normalize_whitespace(mapped: _MappedText) -> None:
        mapped.replace(re.compile(r"\r\n?|\u2028|\u2029"), "\n")
        mapped.replace(re.compile(r"[\t\f\v\u00a0 ]+"), " ")
        mapped.replace(re.compile(r" *\n *"), "\n")
        mapped.replace(re.compile(r"\n{3,}"), "\n\n")

    @staticmethod
    def _normalize_speaker_labels(mapped: _MappedText, config: _NormalizationConfig) -> None:
        for speaker in config.speakers:
            aliases = sorted(set(speaker.aliases + (speaker.canonical,)), key=len, reverse=True)
            choices = "|".join(re.escape(alias) for alias in aliases)
            pattern = re.compile(
                rf"^(?:\[\s*)?(?:{choices})(?:\s*\])?\s*(?::|-)\s*",
                flags=re.IGNORECASE | re.MULTILINE,
            )
            mapped.replace(pattern, f"{speaker.canonical}: ")

    @staticmethod
    def _expand_abbreviations(mapped: _MappedText, config: _NormalizationConfig) -> None:
        for abbreviation in sorted(config.abbreviations, key=lambda item: len(item.source), reverse=True):
            flags = 0 if abbreviation.case_sensitive else re.IGNORECASE
            numeric_context = r"(?=\s*(?::|=)?\s*\d)" if abbreviation.requires_numeric_value else ""
            pattern = re.compile(
                rf"(?<!\w){re.escape(abbreviation.source)}(?!\w){numeric_context}",
                flags=flags,
            )
            mapped.replace(pattern, abbreviation.target)

    @staticmethod
    def _normalize_units(mapped: _MappedText) -> None:
        blood_pressure = re.compile(
            r"(?<![\d/])(?P<systolic>\d{2,3})\s*(?:/|trên)\s*(?P<diastolic>\d{2,3})"
            r"(?:\s*(?:mm\s*hg|mi(?:li|lli)m[eé]t(?:\s+cột)?\s+thủy\s+ngân))?",
            flags=re.IGNORECASE,
        )
        temperature = re.compile(
            r"(?<![\w.,])(?P<value>\d+(?:[.,]\d+)?)\s*(?:°\s*c|độ\s*c)(?!\w)",
            flags=re.IGNORECASE,
        )
        heart_rate = re.compile(
            r"(?<![\w.,])(?P<value>\d+(?:[.,]\d+)?)\s*"
            r"(?:bpm|lần\s*(?:(?:một|mỗi)\s*)?phút|lần\s*/\s*phút|nhịp\s*/\s*phút)(?!\w)",
            flags=re.IGNORECASE,
        )

        mapped.replace(
            blood_pressure,
            lambda match: f"{match.group('systolic')}/{match.group('diastolic')} mmHg",
        )
        mapped.replace(temperature, lambda match: f"{match.group('value')} °C")
        mapped.replace(heart_rate, lambda match: f"{match.group('value')} bpm")
        mapped.replace(re.compile(r"(?i)\bmm\s+hg\b"), "mmHg")
        mapped.replace(re.compile(r"(?i)°\s+c\b"), "°C")

    @staticmethod
    def _infer_speaker_labels(mapped: _MappedText, config: _NormalizationConfig) -> bool:
        """Gắn nhãn người nói cho bản ghi KHÔNG có nhãn. Trả về True nếu đã gắn.

        Không đụng tới bản ghi đã có nhãn: người gõ biết rõ hơn máy, và giữ nguyên
        cũng làm cho việc chuẩn hoá hai lần cho ra cùng một kết quả.
        """
        detection = config.speaker_detection
        if detection is None:
            return False

        choices = "|".join(re.escape(speaker.canonical) for speaker in config.speakers)
        if re.search(rf"^(?:{choices}): ", mapped.text, flags=re.MULTILINE):
            return False

        utterances = _segment_utterances(mapped.text, detection.min_utterances)
        if len(utterances) < detection.min_utterances:
            return False

        labels = _infer_labels([text for _, _, text in utterances], detection, config)
        if all(label is None for label in labels):
            return False

        canonical = {speaker.speaker: speaker.canonical for speaker in config.speakers}
        edits: list[tuple[int, int, str]] = []
        for (start, content_start, _), label in zip(utterances, labels):
            if label is None:
                continue
            # Nhãn phải nằm ĐẦU DÒNG: `_split_turns` tìm `^Bác sĩ: ` theo MULTILINE.
            # Khi cắt theo câu (bản ghi là một khối liền), điểm chèn nằm giữa dòng
            # nên phải xuống dòng trước, nếu không chỉ lượt đầu tiên được nhận.
            newline = "" if start == 0 or mapped.text[start - 1] == "\n" else "\n"
            edits.append((start, content_start, f"{newline}{canonical[label]}: "))
        mapped.splice(edits)
        return True

    @staticmethod
    def _split_turns(mapped: _MappedText, config: _NormalizationConfig) -> list[SpeakerTurn]:
        canonical_speakers = {speaker.canonical.casefold(): speaker.speaker for speaker in config.speakers}
        choices = "|".join(re.escape(speaker.canonical) for speaker in config.speakers)
        header_pattern = re.compile(rf"^(?P<label>{choices}): ", flags=re.MULTILINE)
        headers = list(header_pattern.finditer(mapped.text))
        turns: list[SpeakerTurn] = []

        for index, header in enumerate(headers):
            content_start = header.end()
            content_end = headers[index + 1].start() if index + 1 < len(headers) else len(mapped.text)
            while content_end > content_start and mapped.text[content_end - 1] == "\n":
                content_end -= 1
            original_start, original_end = mapped.source_range(content_start, content_end)
            turns.append(
                SpeakerTurn(
                    speaker=canonical_speakers[header.group("label").casefold()],
                    text=mapped.text[content_start:content_end],
                    normalized_start=content_start,
                    normalized_end=content_end,
                    original_start=original_start,
                    original_end=original_end,
                )
            )
        return turns


# ---- Nhận diện người nói -----------------------------------------------------
#
# Cùng thuật toán với `frontend/lib/speakers.ts` (bản đó vẫn giữ để hiện đúng các
# bản ghi lưu TRƯỚC khi máy chủ biết gắn nhãn). Sửa bộ dấu hiệu thì sửa cả hai,
# hoặc xoá bản frontend khi không còn bản ghi cũ nào.

# Gạch đầu dòng đánh dấu một lượt thoại mới: "– Nội dung", "- Nội dung".
_DIALOGUE_DASH = re.compile(r"^[-–—]\s*")

# KHÔNG dùng `\b`/`\w` cho ranh giới từ ở đây thì vẫn đúng trong Python (regex
# Unicode theo mặc định), nhưng viết tường minh để khớp một-một với bản TypeScript,
# nơi `\w` chỉ là [A-Za-z0-9_] và sẽ khớp nhầm vào giữa từ tiếng Việt.
_WORD_CHAR = r"[^\W_]"


# Ranh giới câu: dấu kết câu + khoảng trắng. Dùng khi cả bản ghi nằm trên một dòng.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")


def _segment_utterances(text: str, min_utterances: int = 2) -> list[tuple[int, int, str]]:
    """Cắt bản ghi thành lượt: (vị trí chèn nhãn, đầu nội dung, nội dung).

    Hai mức, dùng mức sau khi mức trước không ra đủ lượt để coi là hội thoại:

      1. THEO DÒNG — bản ghi gõ tay hoặc tải từ tệp thường mỗi lượt một dòng. Gạch
         đầu dòng là dấu lượt chứ không phải nội dung, nên nhãn gắn vào sẽ THAY chỗ
         gạch đó thay vì đứng cạnh.
      2. THEO CÂU — máy đọc chính tả và người dán từ chat trả về MỘT khối liền không
         xuống dòng. Không có mức này thì cả khối là một lượt duy nhất, dưới ngưỡng
         `min_utterances`, và không nhận diện được gì cả.

    Không có mức thứ ba cho văn bản không có cả dấu chấm: cắt một chuỗi đọc chính tả
    không dấu câu chỉ dựa vào từ khoá là đoán, mà đoán sai ở đây nghĩa là gán lời
    bệnh nhân cho bác sĩ. Thà để nguyên một khối và nói rõ là chưa tách được.
    """
    lines = _segment_by_lines(text)
    if len(lines) >= min_utterances:
        return lines

    sentences = _segment_by_sentences(text)
    return sentences if len(sentences) >= min_utterances else lines


def _segment_by_lines(text: str) -> list[tuple[int, int, str]]:
    utterances: list[tuple[int, int, str]] = []
    for match in re.finditer(r"[^\n]+", text):
        line = match.group(0)
        if not line.strip():
            continue
        dash = _DIALOGUE_DASH.match(line)
        offset = dash.end() if dash else 0
        content = line[offset:].strip()
        if content:
            utterances.append((match.start(), match.start() + offset, content))
    return utterances


def _segment_by_sentences(text: str) -> list[tuple[int, int, str]]:
    utterances: list[tuple[int, int, str]] = []
    cursor = 0
    for piece in _SENTENCE_BREAK.split(text):
        start = text.find(piece, cursor)
        if start < 0:
            continue
        cursor = start + len(piece)
        if piece.strip():
            utterances.append((start, start, piece.strip()))
    return utterances


def _compile_cue(cue: _CueConfig, address_alternation: str) -> tuple[re.Pattern[str], int]:
    body = address_alternation.join(re.escape(part) for part in cue.phrase.split("{address}"))
    if cue.at_start:
        # Đứng đầu lượt VÀ đứng một mình: "Có, đau lắm" là câu đáp của bệnh nhân,
        # còn "Có thấy đau không?" là câu hỏi của bác sĩ.
        #
        # Dấu HAI CHẤM nằm trong tập kết thúc, cùng lý do đó — và vì thiếu nó gây
        # lỗi thật: cue "kế hoạch"/"đánh giá" không bao giờ khớp "Kế hoạch: tiếp
        # tục amlodipine..." hay "Đánh giá: tăng huyết áp chưa kiểm soát", nên câu
        # đó rơi vào luật luân phiên và bị gán cho BỆNH NHÂN. Bộ trích xuất đòi
        # `plan`/`assessment` phải đến từ lượt bác sĩ nên trả `speaker_mismatch`
        # mức critical, và cả lần trích xuất thất bại — mất note của ca khám dù bản
        # ghi đầy đủ. Bác sĩ đọc chính tả rất hay xướng tên mục kèm hai chấm.
        return re.compile(rf"^(?:{body})(?=\s*[:,.!?…]|$)"), cue.weight
    numeric = r"\s*:?\s*\d" if cue.requires_number else ""
    return re.compile(rf"(?<!{_WORD_CHAR})(?:{body})(?!{_WORD_CHAR}){numeric}"), cue.weight


def _score_utterance(
    utterance: str,
    doctor_cues: list[tuple[re.Pattern[str], int]],
    patient_cues: list[tuple[re.Pattern[str], int]],
    question_weight: int,
) -> Speaker | None:
    text = utterance.casefold()
    doctor = sum(len(pattern.findall(text)) * weight for pattern, weight in doctor_cues)
    patient = sum(len(pattern.findall(text)) * weight for pattern, weight in patient_cues)
    if "?" in utterance:
        doctor += question_weight
    if doctor > patient:
        return "doctor"
    if patient > doctor:
        return "patient"
    return None


def _infer_labels(
    utterances: list[str],
    detection: _SpeakerDetectionConfig,
    config: _NormalizationConfig,
) -> list[Speaker | None]:
    """Chấm điểm từng lượt rồi lan ra hai phía theo luật luân phiên.

    Hội thoại khám bệnh gần như luôn hỏi - đáp xen kẽ, nên một lượt đã chắc chắn đủ
    để suy ra cả đoạn quanh nó. Không lượt nào có dấu hiệu thì trả về toàn None và
    bên gọi giữ nguyên bản ghi — không đoán bừa lời của ai trong bệnh án.
    """
    address = "|".join(re.escape(term) for term in detection.address_terms)
    alternation = f"(?:{address})" if address else ""
    doctor_cues = [_compile_cue(cue, alternation) for cue in detection.doctor_cues]
    patient_cues = [_compile_cue(cue, alternation) for cue in detection.patient_cues]

    labels: list[Speaker | None] = [
        _score_utterance(text, doctor_cues, patient_cues, detection.question_weight) for text in utterances
    ]
    first_known = next((index for index, label in enumerate(labels) if label is not None), None)
    if first_known is None:
        return labels

    other: dict[Speaker, Speaker] = {"doctor": "patient", "patient": "doctor"}
    for index in range(first_known - 1, -1, -1):
        labels[index] = other[labels[index + 1]]  # type: ignore[index]
    for index in range(first_known + 1, len(labels)):
        if labels[index] is None:
            labels[index] = other[labels[index - 1]]  # type: ignore[index]
    return labels


def normalize_transcript(
    original_text: str,
    config_path: str | Path | None = None,
    *,
    infer_speaker_labels: bool = True,
) -> TranscriptNormalizationResult:
    return TranscriptNormalizer(config_path=config_path).normalize(
        original_text,
        infer_speaker_labels=infer_speaker_labels,
    )


def _load_config(path: Path) -> _NormalizationConfig:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Transcript normalization config not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid transcript normalization YAML: {path}") from exc

    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError("Transcript normalization config must be a version 1 mapping")

    raw_speakers = raw.get("speaker_aliases")
    if not isinstance(raw_speakers, dict):
        raise ValueError("speaker_aliases must be a mapping")
    speakers: list[_SpeakerConfig] = []
    for speaker in ("doctor", "patient"):
        item = raw_speakers.get(speaker)
        if not isinstance(item, dict) or not isinstance(item.get("canonical"), str):
            raise ValueError(f"speaker_aliases.{speaker}.canonical must be a string")
        aliases = item.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(alias, str) and alias for alias in aliases):
            raise ValueError(f"speaker_aliases.{speaker}.aliases must be a list of strings")
        speakers.append(
            _SpeakerConfig(
                speaker=speaker,  # type: ignore[arg-type]
                canonical=item["canonical"],
                aliases=tuple(aliases),
            )
        )

    raw_abbreviations = raw.get("abbreviations")
    if not isinstance(raw_abbreviations, list):
        raise ValueError("abbreviations must be a list")
    abbreviations: list[_AbbreviationConfig] = []
    for item in raw_abbreviations:
        if not isinstance(item, dict):
            raise ValueError("each abbreviation must be a mapping")
        source = item.get("source")
        target = item.get("target")
        case_sensitive = item.get("case_sensitive", True)
        requires_numeric_value = item.get("requires_numeric_value", False)
        if not isinstance(source, str) or not source or not isinstance(target, str) or not target:
            raise ValueError("abbreviation source and target must be non-empty strings")
        if not isinstance(case_sensitive, bool):
            raise ValueError("abbreviation case_sensitive must be a boolean")
        if not isinstance(requires_numeric_value, bool):
            raise ValueError("abbreviation requires_numeric_value must be a boolean")
        abbreviations.append(_AbbreviationConfig(source, target, case_sensitive, requires_numeric_value))

    sources = [item.source.casefold() for item in abbreviations]
    if len(sources) != len(set(sources)):
        raise ValueError("abbreviation sources must be unique")

    return _NormalizationConfig(
        speakers=tuple(speakers),
        abbreviations=tuple(abbreviations),
        speaker_detection=_load_speaker_detection(raw.get("speaker_detection")),
    )


def _load_speaker_detection(raw: object) -> _SpeakerDetectionConfig | None:
    """Mục `speaker_detection` là TUỲ CHỌN.

    Thiếu mục này thì không bật nhận diện, và bản ghi không nhãn giữ nguyên hành vi
    cũ — file cấu hình của một cơ sở đang chạy sẽ không đổi hành vi chỉ vì nâng cấp
    mã nguồn.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("speaker_detection must be a mapping")

    min_utterances = raw.get("min_utterances", 2)
    question_weight = raw.get("question_weight", 1)
    if not isinstance(min_utterances, int) or min_utterances < 1:
        raise ValueError("speaker_detection.min_utterances must be a positive integer")
    if not isinstance(question_weight, int) or question_weight < 0:
        raise ValueError("speaker_detection.question_weight must be a non-negative integer")

    address_terms = raw.get("address_terms", [])
    if not isinstance(address_terms, list) or not all(isinstance(term, str) and term for term in address_terms):
        raise ValueError("speaker_detection.address_terms must be a list of strings")

    return _SpeakerDetectionConfig(
        min_utterances=min_utterances,
        question_weight=question_weight,
        address_terms=tuple(address_terms),
        doctor_cues=_load_cues(raw.get("doctor_cues"), "doctor_cues"),
        patient_cues=_load_cues(raw.get("patient_cues"), "patient_cues"),
    )


def _load_cues(raw: object, field: str) -> tuple[_CueConfig, ...]:
    """Mỗi mục là một chuỗi, hoặc một mapping có thêm cờ.

    Cho phép viết chuỗi trần vì phần lớn dấu hiệu chỉ là một cụm từ — bắt mọi mục
    phải là mapping sẽ làm file cấu hình dài gấp ba mà không thêm thông tin gì.
    """
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ValueError(f"speaker_detection.{field} must be a list")

    cues: list[_CueConfig] = []
    for item in raw:
        if isinstance(item, str):
            if not item:
                raise ValueError(f"speaker_detection.{field} entries must be non-empty")
            cues.append(_CueConfig(phrase=item, weight=1, at_start=False, requires_number=False))
            continue
        if not isinstance(item, dict):
            raise ValueError(f"each speaker_detection.{field} entry must be a string or mapping")

        phrase = item.get("phrase")
        weight = item.get("weight", 1)
        at_start = item.get("at_start", False)
        requires_number = item.get("requires_number", False)
        if not isinstance(phrase, str) or not phrase:
            raise ValueError(f"speaker_detection.{field}[].phrase must be a non-empty string")
        if not isinstance(weight, int) or weight < 1:
            raise ValueError(f"speaker_detection.{field}[].weight must be a positive integer")
        if not isinstance(at_start, bool) or not isinstance(requires_number, bool):
            raise ValueError(f"speaker_detection.{field}[] flags must be booleans")
        cues.append(
            _CueConfig(
                phrase=phrase,
                weight=weight,
                at_start=at_start,
                requires_number=requires_number,
            )
        )
    return tuple(cues)


def _build_offset_map(sources: list[_SourceChar]) -> list[OffsetMapSegment]:
    if not sources:
        return []

    segments: list[OffsetMapSegment] = []
    normalized_start = 0
    current = sources[0]

    def can_extend(previous: _SourceChar, candidate: _SourceChar) -> bool:
        if previous.exact and candidate.exact:
            return previous.end == candidate.start
        return (
            not previous.exact
            and not candidate.exact
            and previous.start == candidate.start
            and previous.end == candidate.end
        )

    for index in range(1, len(sources) + 1):
        if index < len(sources) and can_extend(sources[index - 1], sources[index]):
            continue
        last = sources[index - 1]
        segments.append(
            OffsetMapSegment(
                normalized_start=normalized_start,
                normalized_end=index,
                original_start=current.start,
                original_end=last.end if current.exact else current.end,
                exact=current.exact,
            )
        )
        if index < len(sources):
            normalized_start = index
            current = sources[index]
    return segments
