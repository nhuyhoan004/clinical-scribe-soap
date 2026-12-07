"""Lưu transcript bác sĩ dán vào (BL-011)."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models.database import Transcript, TranscriptSegment, TranscriptUtterance
from src.transcript.diarization import ROLE_LABELS
from src.transcript.normalizer import normalize_transcript

# Khớp bộ đếm ký tự ở docs/design/ui-flow-wireframe.md mục 4.2.
MAX_TRANSCRIPT_CHARS = 5000
NORMALIZER_VERSION = "v1"
TRANSCRIPT_LANGUAGE = "vi"
PASTE_SOURCE = "paste"
# BL-012: chữ đến từ một tệp bác sĩ tải lên thay vì dán tay. Cùng đường chuẩn hoá,
# chỉ khác nguồn — `transcripts.source` không có CHECK nên không cần migration.
UPLOAD_SOURCE = "upload"
# BL-013: chữ đến từ STT phiên âm một tệp ghi âm (`src/services/recordings.py`).
RECORDING_SOURCE = "recording"


def create_pasted_transcript(session: Session, *, encounter_id: uuid.UUID, raw_content: str) -> Transcript:
    """Transcript bác sĩ dán tay vào (BL-011)."""
    return create_transcript(session, encounter_id=encounter_id, raw_content=raw_content, source=PASTE_SOURCE)


def create_transcript(
    session: Session,
    *,
    encounter_id: uuid.UUID,
    raw_content: str,
    source: str = PASTE_SOURCE,
    recording_id: uuid.UUID | None = None,
) -> Transcript:
    """Chuẩn hoá rồi lưu, giữ nguyên bản thô ở `raw_content`.

    Chuẩn hoá lỗi thì vẫn lưu bản thô và đánh `processing_status='failed'`:
    chữ bác sĩ vừa gõ không được mất, còn agent thì không chạy trên dữ liệu chưa
    chuẩn hoá (span của BL-021 trỏ vào `content`).
    """
    try:
        content = normalize_transcript(raw_content).normalized_text
        processing_status = "ready"
    except (ValueError, TypeError):
        content = raw_content
        processing_status = "failed"

    transcript = Transcript(
        encounter_id=encounter_id,
        recording_id=recording_id,
        source=source,
        raw_content=raw_content,
        content=content,
        normalizer_version=NORMALIZER_VERSION,
        language=TRANSCRIPT_LANGUAGE,
        processing_status=processing_status,
    )
    session.add(transcript)
    session.flush()
    return transcript


def create_diarized_transcript(
    session: Session,
    *,
    encounter_id: uuid.UUID,
    recording_id: uuid.UUID,
    raw_content: str,
    rendered_content: str,
    mapping_ready: bool,
) -> Transcript:
    """Store provider text plus the deterministic speaker-labelled rendering."""

    try:
        # Only a complete doctor/patient mapping may become AI-ready. Neutral
        # ``Người nói A`` previews deliberately stay unnormalised and pending.
        content = normalize_transcript(rendered_content).normalized_text if mapping_ready else rendered_content
        processing_status = "ready" if mapping_ready else "pending"
        speaker_mapping_status = "suggested" if mapping_ready else "needs_review"
    except (ValueError, TypeError):
        content = rendered_content
        processing_status = "failed"
        speaker_mapping_status = "needs_review"

    transcript = Transcript(
        encounter_id=encounter_id,
        recording_id=recording_id,
        source=RECORDING_SOURCE,
        raw_content=raw_content,
        content=content,
        normalizer_version=NORMALIZER_VERSION,
        language=TRANSCRIPT_LANGUAGE,
        processing_status=processing_status,
        speaker_mapping_status=speaker_mapping_status,
    )
    session.add(transcript)
    session.flush()
    return transcript


def _render_from_utterances(utterances: list[TranscriptUtterance]) -> str:
    """Dựng lại nội dung transcript từ các lượt đã lưu.

    Lặp đúng phép nhóm của `src/stt/orchestrator.py::_render_utterances`: các lượt
    liên tiếp cùng nhãn vai gộp thành một dòng. Giữ nguyên phép nhóm đó là điều
    kiện để `turn_index` trong bản đồ nguồn của những note đã sinh vẫn trỏ đúng
    chỗ sau khi bác sĩ sửa một lượt.
    """

    lines: list[tuple[str, list[str]]] = []
    for utterance in utterances:
        label = ROLE_LABELS.get(utterance.role, "Không rõ người nói")
        if lines and lines[-1][0] == label:
            lines[-1][1].append(utterance.text)
        else:
            lines.append((label, [utterance.text]))
    return "\n".join(f"{label}: {' '.join(parts)}" for label, parts in lines)


def update_utterance_text(
    session: Session,
    *,
    transcript: Transcript,
    utterance_id: str,
    text: str,
) -> TranscriptUtterance:
    """Sửa nội dung một lượt thoại và dựng lại `content` từ toàn bộ các lượt.

    Cố ý KHÔNG chặn gì: bác sĩ sửa được kể cả sau khi đã sinh note. Bản đồ nguồn
    của note đọc từ snapshot v1 đóng băng lúc sinh, nên note đã có không đổi theo.

    Chỉ đụng tới CHỮ. Mốc thời gian, cụm người nói và vai đều giữ nguyên — sửa
    một từ nghe nhầm không được phép làm lệch đồng hồ audio hay đổi ai đã nói.
    """

    utterance = session.scalar(
        select(TranscriptUtterance).where(
            TranscriptUtterance.transcript_id == transcript.id,
            TranscriptUtterance.utterance_id == utterance_id,
        )
    )
    if utterance is None:
        raise LookupError("Không tìm thấy lượt thoại này trong bản ghi")

    cleaned = " ".join(text.split())
    if not cleaned:
        raise ValueError("Nội dung lượt thoại không được để trống")

    utterance.text = cleaned
    # `transcript_segments` giữ bản sao cùng chữ cho đường đối chiếu nguồn; để
    # lệch nhau thì hai màn hình cùng một lượt lại hiện hai nội dung khác nhau.
    segment = session.scalar(
        select(TranscriptSegment).where(
            TranscriptSegment.transcript_id == transcript.id,
            TranscriptSegment.provider_segment_id == utterance_id,
        )
    )
    if segment is not None:
        segment.text = cleaned

    session.flush()
    utterances = list(
        session.scalars(
            select(TranscriptUtterance)
            .where(TranscriptUtterance.transcript_id == transcript.id)
            .order_by(TranscriptUtterance.ordinal)
        ).all()
    )
    transcript.content = normalize_transcript(
        _render_from_utterances(utterances),
        infer_speaker_labels=False,
    ).normalized_text
    session.flush()
    return utterance
