"""Duyệt từng mã ICD (BL-054) và ký duyệt note (BL-055).

Bác sĩ chủ động chấp nhận mã phù hợp; mã còn để nguyên sẽ được ghi là đã bỏ trong
cùng transaction ký. Sau khi ký thì mọi quyết định ICD đều bị khoá.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from src.models.database import (
    IcdCode,
    IcdSuggestionStatus,
    Note,
    NoteIcdSuggestion,
    NoteMissingField,
    NoteStatus,
    NoteVersion,
    Transcript,
    TranscriptUtterance,
)
from src.models.schemas import (
    NoteSourceAudioItem,
    NoteSourceEvidenceItem,
    NoteSourceFactReview,
    NoteSourceMap,
    NoteSourceMapItem,
    NoteSourceTurnItem,
)

SNAPSHOT_FIELDS = ("subjective", "objective", "assessment", "plan", "status", "note_type")


@dataclass(frozen=True)
class IcdSuggestionRow:
    """Một dòng gợi ý đã ghép sẵn với danh mục ICD."""

    id: uuid.UUID
    code: str
    description: str
    rank: int | None
    confidence: float | None
    rationale: str | None
    status: str
    retrieval_mode: str
    reliability: str
    requires_manual_confirmation: bool
    icd_automation_eligible: bool
    source: str


def list_icd_suggestions(session: Session, note_id: uuid.UUID) -> list[IcdSuggestionRow]:
    """Gợi ý của một note theo THỨ HẠNG của bước xếp lại, hạng 1 trước.

    Sắp theo `rank`, KHÔNG theo `confidence`. `confidence` là điểm RRF của bộ tra;
    sau khi LLM xếp lại thì điểm đó không còn khớp thứ tự lâm sàng, và sắp theo nó
    là hoàn tác đúng việc bước xếp lại vừa làm — trên ca viêm phổi trong dữ liệu
    demo, nó đẩy C34.3 (u ác tính phổi) lên trên J18.1 (viêm phổi thùy).

    Dòng cũ chưa có `rank` (trước revision 20260813_09) xuống cuối và vẫn xếp theo
    điểm như trước, nên dữ liệu đã lưu không bị đảo lộn.
    """
    query = (
        select(NoteIcdSuggestion, IcdCode)
        .join(IcdCode, IcdCode.id == NoteIcdSuggestion.icd_code_id)
        .where(NoteIcdSuggestion.note_id == note_id)
        .order_by(
            NoteIcdSuggestion.rank.asc().nullslast(),
            NoteIcdSuggestion.confidence.desc().nullslast(),
            IcdCode.code,
        )
    )
    return [
        IcdSuggestionRow(
            id=suggestion.id,
            code=code.code,
            description=code.description,
            rank=suggestion.rank,
            confidence=suggestion.confidence,
            rationale=suggestion.rationale,
            status=suggestion.status,
            retrieval_mode=suggestion.retrieval_mode,
            reliability=suggestion.reliability,
            requires_manual_confirmation=suggestion.requires_manual_confirmation,
            icd_automation_eligible=suggestion.status == IcdSuggestionStatus.ACCEPTED.value,
            source=suggestion.source,
        )
        for suggestion, code in session.execute(query).all()
    ]


def clear_note_icd_suggestions(session: Session, note_id: uuid.UUID) -> None:
    """Remove suggestions tied to an obsolete Assessment before re-retrieval."""

    session.execute(delete(NoteIcdSuggestion).where(NoteIcdSuggestion.note_id == note_id))


def reject_pending_icd_suggestions(session: Session, note_id: uuid.UUID) -> list[NoteIcdSuggestion]:
    """Chuyển mọi mã chưa chọn thành `rejected` trong transaction ký hiện tại."""
    query = select(NoteIcdSuggestion).where(
        NoteIcdSuggestion.note_id == note_id,
        NoteIcdSuggestion.status == IcdSuggestionStatus.SUGGESTED.value,
    )
    suggestions = list(session.scalars(query).all())
    for suggestion in suggestions:
        suggestion.status = IcdSuggestionStatus.REJECTED.value
    return suggestions


def get_note_icd_suggestion(
    session: Session, *, note_id: uuid.UUID, suggestion_id: uuid.UUID
) -> NoteIcdSuggestion | None:
    """Ràng `note_id` vào câu truy vấn để không sửa được gợi ý của note khác."""
    query = select(NoteIcdSuggestion).where(
        NoteIcdSuggestion.id == suggestion_id,
        NoteIcdSuggestion.note_id == note_id,
    )
    return session.scalar(query)


# ---- Đọc note đã lưu ---------------------------------------------------------


def list_encounter_notes(session: Session, encounter_id: uuid.UUID) -> list[Note]:
    """Note đã lưu của một ca khám, mới nhất trước.

    Giao diện cần cái này để mở lại đúng bản nháp sau khi tải lại trang: bản
    nháp nằm trong CSDL ngay khi agent chạy xong, nhưng nếu không có đường đọc
    theo ca khám thì client mất `note_id` là mất luôn đường về.
    """
    # `id` là tiêu chí phụ để thứ tự luôn xác định: hai note tạo trong cùng một
    # transaction có `created_at` giống nhau (Postgres lấy `now()` theo transaction),
    # và giao diện lấy phần tử đầu nên không thể để thứ tự tuỳ ý.
    query = (
        select(Note)
        # Bỏ bản nháp đã xoá mềm: nó vẫn nằm trong bảng để `audit_logs` còn chỗ trỏ
        # vào (xem revision 20260813_11), nhưng với giao diện thì nó không tồn tại.
        .where(Note.encounter_id == encounter_id, Note.deleted_at.is_(None))
        .order_by(Note.created_at.desc(), Note.id.desc())
    )
    return list(session.scalars(query).all())


def mark_note_deleted(note: Note, *, now: datetime | None = None) -> None:
    """Đánh dấu bản nháp là đã xoá. KHÔNG xoá dòng — xem revision 20260813_11."""
    note.deleted_at = now or datetime.now(UTC)


# ---- Checklist trường còn thiếu (BL-053) -------------------------------------


def list_missing_fields(session: Session, note_id: uuid.UUID) -> list[NoteMissingField]:
    """Giữ cố định thứ tự checklist khi bác sĩ đánh dấu đã kiểm."""
    query = (
        select(NoteMissingField)
        .where(NoteMissingField.note_id == note_id)
        .order_by(NoteMissingField.field, NoteMissingField.id)
    )
    return list(session.scalars(query).all())


def resolve_note_missing_field(session: Session, note_id: uuid.UUID, field: str) -> None:
    """Remove a missing-field warning once the clinician has supplied that field."""

    session.execute(
        delete(NoteMissingField).where(
            NoteMissingField.note_id == note_id,
            NoteMissingField.field == field,
        )
    )


def ensure_note_missing_field(
    session: Session,
    note_id: uuid.UUID,
    *,
    field: str,
    reason: str,
    question_hint: str,
) -> None:
    """Create or reopen a warning when a clinician clears a required review field."""

    item = session.scalar(
        select(NoteMissingField).where(
            NoteMissingField.note_id == note_id,
            NoteMissingField.field == field,
        )
    )
    if item is None:
        session.add(
            NoteMissingField(
                note_id=note_id,
                field=field,
                severity="warning",
                reason=reason,
                question_hint=question_hint,
            )
        )
        return
    item.severity = "warning"
    item.reason = reason
    item.question_hint = question_hint
    item.acknowledged_at = None
    item.acknowledged_by_user_id = None


def count_unacknowledged_missing_fields(session: Session, note_id: uuid.UUID) -> int:
    query = (
        select(func.count())
        .select_from(NoteMissingField)
        .where(NoteMissingField.note_id == note_id, NoteMissingField.acknowledged_at.is_(None))
    )
    return session.scalar(query) or 0


def auto_acknowledge_missing_fields(
    session: Session,
    note_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> list[str]:
    """Đóng mọi mục còn lại trong cùng transaction ký, trả về tên trường đã đóng.

    Bác sĩ đã thấy cảnh báo liệt kê đúng những mục này ở hộp thoại và vẫn chọn
    ký. Không đóng chúng thì bảng checklist của một note đã ký vĩnh viễn hiện
    "còn N mục chưa xử lý" mà không còn đường nào tick — hồ sơ nói sai về chính
    nó. Đây là cùng nguyên tắc với mã ICD chưa chọn: một mặc định an toàn, ghi
    rõ, áp trong transaction ký.
    """

    moment = now or datetime.now(UTC)
    pending = list(
        session.scalars(
            select(NoteMissingField).where(
                NoteMissingField.note_id == note_id,
                NoteMissingField.acknowledged_at.is_(None),
            )
        ).all()
    )
    for item in pending:
        acknowledge_missing_field(item, user_id=user_id, now=moment)
    return [item.field for item in pending]


def get_note_missing_field(session: Session, *, note_id: uuid.UUID, item_id: uuid.UUID) -> NoteMissingField | None:
    """Ràng `note_id` vào truy vấn để không kiểm hộ checklist của note khác."""
    query = select(NoteMissingField).where(
        NoteMissingField.id == item_id,
        NoteMissingField.note_id == note_id,
    )
    return session.scalar(query)


def acknowledge_missing_field(item: NoteMissingField, *, user_id: uuid.UUID, now: datetime | None = None) -> None:
    """Đặt cả hai trường cùng lúc — CHECK `acknowledgement_complete` đòi vậy."""
    item.acknowledged_at = now or datetime.now(UTC)
    item.acknowledged_by_user_id = user_id


def note_has_content(note: Note) -> bool:
    return any((getattr(note, field) or "").strip() for field in ("subjective", "objective", "assessment", "plan"))


def snapshot_note(
    session: Session,
    *,
    note: Note,
    actor_user_id: uuid.UUID,
    change_reason: str,
    extra: dict[str, Any] | None = None,
) -> NoteVersion:
    """Ghi một dòng `note_versions`. Không commit — người gọi giữ ranh giới transaction.

    Đánh số tiếp theo số lớn nhất đang có, nên khi BL-050 bổ sung phiên bản của
    nó thì thứ tự vẫn đúng mà không phải sửa lại chỗ này.

    `extra` để bản v1 mang theo output có cấu trúc của AI (`fact_ids` của từng
    câu SOAP). `content_snapshot` là JSONB nên chỗ này thay được cho một bảng
    riêng, và BL-051 sau này đọc lại được span mà không cần migration.
    """
    current_max = session.scalar(select(func.max(NoteVersion.version_number)).where(NoteVersion.note_id == note.id))
    snapshot: dict[str, Any] = {field: getattr(note, field) for field in SNAPSHOT_FIELDS}
    snapshot["status"] = str(snapshot["status"])
    if extra:
        snapshot.update(extra)

    version = NoteVersion(
        note_id=note.id,
        created_by_user_id=actor_user_id,
        version_number=(current_max or 0) + 1,
        content_snapshot=snapshot,
        change_reason=change_reason,
    )
    session.add(version)
    return version


def list_note_versions(session: Session, note_id: uuid.UUID) -> list[NoteVersion]:
    """Lịch sử phiên bản của một note, mới nhất trước.

    Mỗi dòng là bản snapshot TRƯỚC một lần sửa (`PATCH`) hoặc lúc ký — không
    phải bản hiện tại, bản hiện tại luôn nằm trên chính `notes`.
    """
    query = select(NoteVersion).where(NoteVersion.note_id == note_id).order_by(NoteVersion.version_number.desc())
    return list(session.scalars(query).all())


_ATTRIBUTION_PRIORITY = {"attributed": 0, "unknown": 1, "ambiguous": 2, "overlap": 3}


def _source_audio_map(
    session: Session,
    note: Note,
    turns: list[NoteSourceTurnItem],
) -> tuple[uuid.UUID | None, dict[int, NoteSourceAudioItem]]:
    """Ghép turn canonical với đồng hồ audio mà không dùng fuzzy match ở UI.

    STT render các utterance liên tiếp có cùng nhãn vai thành một dòng transcript.
    Normalizer sau đó tạo đúng một ``turn_index`` cho mỗi dòng bác sĩ/bệnh nhân.
    Dựng lại cùng phép nhóm theo thứ tự cho phép map chính xác ngay cả khi giữa
    hai nguồn lâm sàng có lời của người chăm sóc hoặc đoạn chưa rõ người nói.
    """

    if note.source_transcript_id is None:
        return None, {}
    transcript = session.get(Transcript, note.source_transcript_id)
    if transcript is None or transcript.recording_id is None:
        return None, {}

    utterances = list(
        session.scalars(
            select(TranscriptUtterance)
            .where(TranscriptUtterance.transcript_id == transcript.id)
            .order_by(TranscriptUtterance.ordinal)
        ).all()
    )
    groups: list[dict[str, Any]] = []
    for utterance in utterances:
        if groups and groups[-1]["role"] == utterance.role:
            group = groups[-1]
            group["end_ms"] = utterance.end_ms
            if _ATTRIBUTION_PRIORITY[utterance.attribution_status] > _ATTRIBUTION_PRIORITY[group["status"]]:
                group["status"] = utterance.attribution_status
        else:
            groups.append(
                {
                    "role": utterance.role,
                    "start_ms": utterance.start_ms,
                    "end_ms": utterance.end_ms,
                    "status": utterance.attribution_status,
                }
            )

    audio_by_turn: dict[int, NoteSourceAudioItem] = {}
    group_index = 0
    for turn in turns:
        while group_index < len(groups) and groups[group_index]["role"] != turn.speaker:
            group_index += 1
        if group_index >= len(groups):
            break
        group = groups[group_index]
        audio_by_turn[turn.turn_index] = NoteSourceAudioItem(
            start_ms=group["start_ms"],
            end_ms=group["end_ms"],
            attribution_status=group["status"],
        )
        group_index += 1

    return transcript.recording_id, audio_by_turn


def note_review_profile(session: Session, note_id: uuid.UUID) -> str:
    """Profile đã sinh ra note này, đọc từ snapshot v1.

    Không đọc `get_settings()`: một note phải giữ nguyên cách xử lý của profile
    đã tạo ra nó, kể cả sau khi cấu hình máy chủ đổi. Note cũ chưa ghi khoá này
    mặc định là `strict` — đúng hành vi chúng được sinh ra.
    """

    version = session.scalar(
        select(NoteVersion).where(NoteVersion.note_id == note_id, NoteVersion.version_number == 1).limit(1)
    )
    snapshot = version.content_snapshot if version else {}
    return str(snapshot.get("review_profile", "strict"))


def build_note_source_map(session: Session, note_id: uuid.UUID) -> NoteSourceMap:
    """Dựng bản đồ câu SOAP -> dữ kiện nguồn từ snapshot v1 của note (BL-051).

    Snapshot v1 (ghi lúc agent tạo nháp — xem `snapshot_note`) là nơi DUY NHẤT
    còn giữ `soap_structured`/`clinical_facts`/`transcript_turns`; `state` của
    lượt chạy graph đã mất ngay sau khi request kết thúc. Note tạo trước khi
    BL-051 tồn tại (hoặc tạo tay, không qua agent) không có các khoá này —
    trả `available=False` thay vì lỗi hay bảng rỗng gây hiểu lầm.
    """
    version = session.scalar(
        select(NoteVersion).where(NoteVersion.note_id == note_id, NoteVersion.version_number == 1).limit(1)
    )
    snapshot = version.content_snapshot if version else {}
    soap_structured = snapshot.get("soap_structured")
    clinical_facts = snapshot.get("clinical_facts")
    transcript_turns = snapshot.get("transcript_turns")
    if not soap_structured or clinical_facts is None or transcript_turns is None:
        return NoteSourceMap(available=False)

    sections = {
        section: [NoteSourceMapItem(text=item["text"], fact_ids=item["fact_ids"]) for item in items]
        for section, items in soap_structured.items()
        if section in ("subjective", "objective", "assessment", "plan")
    }
    evidence = {
        fact["fact_id"]: [
            NoteSourceEvidenceItem(turn_index=item["turn_index"], quote=item["quote"])
            for item in fact.get("evidence", [])
        ]
        for fact in clinical_facts
    }
    turns = [
        NoteSourceTurnItem(turn_index=turn["turn_index"], speaker=turn["speaker"], text=turn["text"])
        for turn in transcript_turns
    ]
    # Only facts the draft actually kept can carry a marker; a `strict` run has
    # already removed everything reviewable, so this stays empty there.
    fact_review = {
        fact["fact_id"]: NoteSourceFactReview(
            review_status=fact.get("review_status", "accepted"),
            review_issue_types=list(fact.get("review_issue_types", [])),
        )
        for fact in clinical_facts
        if fact.get("review_status") == "warning_review"
    }
    note = session.get(Note, note_id)
    recording_id, turn_audio = _source_audio_map(session, note, turns) if note is not None else (None, {})
    return NoteSourceMap(
        available=True,
        sections=sections,
        evidence=evidence,
        turns=turns,
        recording_id=recording_id,
        turn_audio=turn_audio,
        review_profile=snapshot.get("review_profile", "strict"),
        fact_review=fact_review,
    )


def apply_signature(note: Note, *, signer_id: uuid.UUID, now: datetime | None = None) -> None:
    """Đặt cả ba trường chữ ký cùng lúc — CHECK `signoff_complete` từ chối ký nửa vời."""
    note.status = NoteStatus.APPROVED
    note.signed_by_user_id = signer_id
    note.signed_at = now or datetime.now(UTC)
