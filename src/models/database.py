"""PostgreSQL persistence models for the clinical-note domain."""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Enum as SqlEnum
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, TimestampMixin


# Bác sĩ phụ trách ca khám tự rà soát và ký note của mình — không có vai người
# duyệt thứ hai, nên không còn trạng thái trung gian `pending_review`. HITL vẫn
# nguyên vẹn: AI chỉ sinh ra `draft`, chỉ con người mới chuyển sang `approved`.
class NoteStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"


class UserRole(StrEnum):
    CLINICIAN = "clinician"
    ADMIN = "admin"


class AuditAction(StrEnum):
    """Finite, reviewable names for security-relevant events.

    Failed events matter as much as successful ones: a run of `auth.login_failed`
    against one account is the only thing that distinguishes a forgetful doctor
    from someone working through a password list, and `auth.refresh_reuse_detected`
    is the sole signal that a refresh token exists in two places at once.
    """

    CREATE_PATIENT = "patient.create"
    CREATE_ENCOUNTER = "encounter.create"
    RUN_AGENT = "agent.run"
    GUARDRAIL_OUT_OF_SCOPE = "agent.guardrail.out_of_scope"
    GUARDRAIL_DIAGNOSIS_TREATMENT = "agent.guardrail.diagnosis_treatment"
    GUARDRAIL_PROMPT_INJECTION = "agent.guardrail.prompt_injection"
    GUARDRAIL_FAILURE = "agent.guardrail.failure"
    EDIT_NOTE = "note.edit"
    DELETE_NOTE = "note.delete"
    APPROVE_ICD = "icd.approve"
    REJECT_ICD = "icd.reject"
    ADD_MANUAL_ICD = "icd.add_manual"
    SIGN_NOTE = "note.sign"
    EXPORT_NOTE_PDF = "note.export_pdf"
    LOGIN_SUCCEEDED = "auth.login_succeeded"
    LOGIN_FAILED = "auth.login_failed"
    LOGIN_LOCKED = "auth.login_locked"
    LOGOUT = "auth.logout"
    REFRESH_REUSE_DETECTED = "auth.refresh_reuse_detected"
    SYSTEM_MIGRATION = "system.migration"
    CREATE_USER = "user.create"
    ACTIVATE_USER = "user.activate"
    DEACTIVATE_USER = "user.deactivate"
    DELETE_USER = "user.delete"
    DELETE_ENCOUNTER = "encounter.delete"
    EDIT_PATIENT = "patient.edit"
    CONFIRM_TRANSCRIPT_SPEAKERS = "transcript.speaker_mapping"
    UPDATE_REVIEW_PROFILE = "user.review_profile"
    EDIT_TRANSCRIPT = "transcript.edit"


# Tên mục của note mà `audit_logs.changed_fields` được phép nhắc tới. Danh sách
# này lặp lại trong CHECK constraint của `20260804_06`: đây là *tên trường*, cố
# ý không phải giá trị, nên admin trả lời được "bác sĩ sửa mục nào" mà vẫn không
# đọc được nội dung bệnh án.
AUDIT_CHANGED_FIELD_NAMES = (
    "subjective",
    "objective",
    "assessment",
    "plan",
    "status",
    "note_type",
    "signed_at",
    "signed_by_user_id",
)


# Cột `encounters.status` vẫn là String thô (khớp CHECK constraint của
# `20260730_01_initial_clinical_schema.py`), enum này chỉ để validate input ở
# tầng schema (BL-010) — không đổi kiểu cột, không cần migration mới.
class EncounterStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    CANCELLED = "cancelled"


# Chỉ validate ở tầng schema (BL-054); cột vẫn là String khớp CHECK constraint.
# Chỉ bác sĩ chuyển khỏi `suggested` — không có đường tự động `accepted`.
class IcdSuggestionStatus(StrEnum):
    SUGGESTED = "suggested"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


# `blocking` chặn pipeline trước khi có note (BL-016), nên thực tế chỉ `warning`
# được lưu; vẫn giữ cả hai để khớp output của BL-024.
class MissingFieldSeverity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_role", "role"),
        CheckConstraint("role IN ('clinician', 'admin')", name="role_valid"),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count_non_negative"),
        CheckConstraint("review_profile IN ('strict', 'minimal')", name="review_profile_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(50), nullable=False, server_default="clinician")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # Mức độ chặt của việc rà soát bản nháp. `strict` là hành vi mặc định và là
    # hành vi mọi tài khoản đang chạy; `minimal` giữ dữ kiện cần rà soát lại trong
    # bản nháp và đánh dấu. Note ghi lại profile lúc sinh nên đổi giá trị này
    # KHÔNG làm đổi các bản nháp đã có.
    review_profile: Mapped[str] = mapped_column(String(16), nullable=False, server_default="strict")
    # Trạng thái khoá đăng nhập (BL-004). Để trên `users` chứ không để trong bộ
    # nhớ tiến trình: backend chạy nhiều worker/nhiều replica, đếm trong RAM thì
    # cứ đổi worker là bộ đếm về 0 và cái khoá 5 phút thành vô nghĩa.
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RefreshToken(Base):
    """Phiên đăng nhập của một người dùng — mỗi dòng là một refresh token.

    Access token cố tình để stateless (không tra DB) cho rẻ; cái giá là không
    thu hồi được trước hạn. Refresh token thì ngược lại: có bảng này nên
    logout / phát hiện dùng lại token cũ mới thu hồi được thật. Đây là câu trả
    lời cho câu hỏi còn mở "JWT stateless hay có bảng phiên?" trong
    docs/architecture/database_guide.md.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index("ix_refresh_tokens_expires_at", "expires_at"),
    )

    # id chính là claim `jti` trong token -> tra ngược từ token về phiên.
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # SHA-256 của chuỗi token. Rò rỉ bảng này không cho phép ai đăng nhập lại:
    # muốn dùng được vẫn phải có chuỗi gốc, mà chuỗi gốc không nằm ở đây.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Token nào đã thay thế token này khi xoay vòng. Có cột này thì token cũ bị
    # dùng lại là dấu hiệu bị đánh cắp, không phải lỗi vặt của client.
    replaced_by_token_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("refresh_tokens.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Patient(TimestampMixin, Base):
    __tablename__ = "patients"
    __table_args__ = (
        Index("ix_patients_created_by_created_at", "created_by_user_id", "created_at"),
        CheckConstraint("gender IN ('male', 'female', 'other', 'unknown')", name="gender_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_identifier: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    legal_name: Mapped[str] = mapped_column(String(300), nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unknown")
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class PatientVersion(Base):
    """Một lần sửa thông tin bệnh nhân — snapshot giá trị TRƯỚC khi ghi đè.

    Hồ sơ y tế không được xoá; gõ sai tên/ngày sinh thì sửa bằng cách tạo một
    bản mới đè lên, không phải xoá bản cũ. Bảng này giữ lại bản cũ để tra được
    "trước khi sửa nó là gì" — cùng khuôn với `NoteVersion`/`snapshot_note`.
    """

    __tablename__ = "patient_versions"
    __table_args__ = (UniqueConstraint("patient_id", "version_number", name="uq_patient_versions_patient_version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("patients.id", ondelete="CASCADE"), nullable=False
    )
    changed_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    change_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Encounter(TimestampMixin, Base):
    __tablename__ = "encounters"
    __table_args__ = (
        Index("ix_encounters_patient_occurred_at", "patient_id", "occurred_at"),
        Index("ix_encounters_clinician_id", "clinician_id"),
        UniqueConstraint("id", "patient_id", name="uq_encounters_id_patient_id"),
        UniqueConstraint("id", "clinician_id", name="uq_encounters_id_clinician_id"),
        CheckConstraint("status IN ('open', 'closed', 'cancelled')", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("patients.id", ondelete="RESTRICT"), nullable=False
    )
    clinician_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    encounter_type: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False, server_default="open")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Recording(Base):
    __tablename__ = "recordings"
    __table_args__ = (
        Index("ix_recordings_encounter_id", "encounter_id"),
        UniqueConstraint("id", "encounter_id", name="uq_recordings_id_encounter_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    encounter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False
    )
    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    storage_uri: Mapped[str] = mapped_column(String(1000), nullable=False)
    canonical_storage_uri: Mapped[str | None] = mapped_column(String(1000))
    original_filename: Mapped[str | None] = mapped_column(String(500))
    mime_type: Mapped[str | None] = mapped_column(String(100))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    transcription_model: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    canonical_checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Transcript(TimestampMixin, Base):
    __tablename__ = "transcripts"
    __table_args__ = (
        Index("ix_transcripts_encounter_id", "encounter_id"),
        Index("ix_transcripts_recording_id", "recording_id"),
        UniqueConstraint("id", "encounter_id", name="uq_transcripts_id_encounter_id"),
        CheckConstraint("processing_status IN ('pending', 'ready', 'failed')", name="processing_status_valid"),
        CheckConstraint(
            "speaker_mapping_status IN ('not_applicable', 'suggested', 'needs_review', 'confirmed')",
            name="speaker_mapping_status_valid",
        ),
        ForeignKeyConstraint(
            ["recording_id", "encounter_id"],
            ["recordings.id", "recordings.encounter_id"],
            name="fk_transcripts_recording_encounter_recordings",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    encounter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False
    )
    recording_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recordings.id", ondelete="RESTRICT")
    )
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    raw_content: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    normalizer_version: Mapped[str] = mapped_column(String(20), nullable=False, server_default="v1")
    language: Mapped[str] = mapped_column(String(20), nullable=False, server_default="en")
    processing_status: Mapped[str] = mapped_column(String(50), nullable=False, server_default="ready")
    speaker_mapping_status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="not_applicable")


class TranscriptSegment(Base):
    """Immutable diarized STT segment with provider-owned speaker identity."""

    __tablename__ = "transcript_segments"
    __table_args__ = (
        UniqueConstraint("transcript_id", "provider_segment_id", name="uq_transcript_segments_transcript_segment"),
        UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_segments_transcript_ordinal"),
        Index("ix_transcript_segments_transcript_id", "transcript_id"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("start_seconds >= 0", name="start_nonnegative"),
        CheckConstraint("end_seconds > start_seconds", name="time_range_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False
    )
    provider_segment_id: Mapped[str] = mapped_column(String(100), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    speaker_id: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranscriptSpeakerAssignment(TimestampMixin, Base):
    """Suggested/confirmed semantic role for one complete speaker cluster."""

    __tablename__ = "transcript_speaker_assignments"
    __table_args__ = (
        UniqueConstraint("transcript_id", "speaker_id", name="uq_transcript_speaker_assignments_transcript_speaker"),
        Index("ix_transcript_speaker_assignments_transcript_id", "transcript_id"),
        CheckConstraint(
            "suggested_role IN ('doctor', 'patient', 'caregiver', 'clinician_other', 'other', 'unknown')",
            name="suggested_role_valid",
        ),
        CheckConstraint(
            "confirmed_role IS NULL OR confirmed_role IN ('doctor', 'patient')",
            name="confirmed_role_valid",
        ),
        CheckConstraint("assignment_source IN ('llm', 'fallback', 'clinician')", name="assignment_source_valid"),
        CheckConstraint(
            "review_status IN ('suggested', 'needs_review', 'confirmed')",
            name="review_status_valid",
        ),
        CheckConstraint(
            "(review_status = 'confirmed') = (confirmed_role IS NOT NULL)",
            name="confirmation_complete",
        ),
        CheckConstraint(
            "(reviewed_at IS NULL) = (reviewed_by_user_id IS NULL)",
            name="reviewer_complete",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False
    )
    speaker_id: Mapped[str] = mapped_column(String(64), nullable=False)
    suggested_role: Mapped[str] = mapped_column(String(32), nullable=False)
    confirmed_role: Mapped[str | None] = mapped_column(String(32))
    assignment_source: Mapped[str] = mapped_column(String(32), nullable=False, server_default="llm")
    evidence_segment_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    requires_review: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    classifier_model: Mapped[str] = mapped_column(String(255), nullable=False)
    classifier_prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="needs_review")
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SttJob(Base):
    """Durable, exactly-one-attempt final transcription job for one recording."""

    __tablename__ = "stt_jobs"
    __table_args__ = (
        UniqueConstraint("recording_id", name="uq_stt_jobs_recording_id"),
        Index("ix_stt_jobs_status_created_at", "status", "created_at"),
        CheckConstraint("status IN ('queued', 'processing', 'succeeded', 'failed')", name="status_valid"),
        CheckConstraint("attempt_count >= 0 AND attempt_count <= 1", name="attempt_count_valid"),
        CheckConstraint(
            "(status = 'succeeded') = (transcript_id IS NOT NULL)",
            name="success_has_transcript",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recording_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recordings.id", ondelete="RESTRICT"), nullable=False
    )
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="queued")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    pipeline_version: Mapped[str] = mapped_column(String(32), nullable=False, server_default="stt_v2")
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranscriptWord(Base):
    """Immutable word annotation on the canonical recording clock."""

    __tablename__ = "transcript_words"
    __table_args__ = (
        UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_words_transcript_ordinal"),
        UniqueConstraint("transcript_id", "word_id", name="uq_transcript_words_transcript_word"),
        Index("ix_transcript_words_transcript_id", "transcript_id"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("start_ms >= 0 AND end_ms > start_ms", name="time_range_valid"),
        CheckConstraint(
            "attribution_status IN ('attributed', 'ambiguous', 'overlap', 'unknown')",
            name="attribution_status_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False
    )
    word_id: Mapped[str] = mapped_column(String(100), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_cluster_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    attribution_status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_chunk_id: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_word_id: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranscriptSpeakerSpan(Base):
    __tablename__ = "transcript_speaker_spans"
    __table_args__ = (
        UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_speaker_spans_transcript_ordinal"),
        Index("ix_transcript_speaker_spans_transcript_id", "transcript_id"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("start_ms >= 0 AND end_ms > start_ms", name="time_range_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False
    )
    span_id: Mapped[str] = mapped_column(String(100), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_cluster_id: Mapped[str] = mapped_column(String(64), nullable=False)
    is_overlap: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranscriptUtterance(Base):
    __tablename__ = "transcript_utterances"
    __table_args__ = (
        UniqueConstraint("transcript_id", "ordinal", name="uq_transcript_utterances_transcript_ordinal"),
        UniqueConstraint("transcript_id", "utterance_id", name="uq_transcript_utterances_transcript_utterance"),
        Index("ix_transcript_utterances_transcript_id", "transcript_id"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("start_ms >= 0 AND end_ms > start_ms", name="time_range_valid"),
        CheckConstraint("first_word_ordinal >= 0 AND last_word_ordinal >= first_word_ordinal", name="word_range_valid"),
        CheckConstraint(
            "role IN ('doctor', 'patient', 'caregiver', 'clinician_other', 'other', 'unknown')",
            name="role_valid",
        ),
        CheckConstraint(
            "attribution_status IN ('attributed', 'ambiguous', 'overlap', 'unknown')",
            name="attribution_status_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False
    )
    utterance_id: Mapped[str] = mapped_column(String(100), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_cluster_id: Mapped[str | None] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32), nullable=False, server_default="unknown")
    attribution_status: Mapped[str] = mapped_column(String(32), nullable=False)
    first_word_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    last_word_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranscriptUpload(Base):
    """Tệp gốc bác sĩ tải lên để tạo transcript (BL-012).

    **Vì sao không dùng `recordings`?** `database_guide.md` mục 3 định nghĩa
    `recordings` là *metadata của file audio*, tồn tại TRƯỚC khi có transcript để
    job ASR bóc băng và thử lại khi lỗi; mục 4 còn cho admin đọc metadata của nó.
    Tệp .docx/.txt thì ngược lại — chữ trong tệp CHÍNH LÀ transcript, không có
    bước ASR nào — và tên tệp có thể chứa tên bệnh nhân, nên đưa vào `recordings`
    là âm thầm mở PHI cho admin. Bảng riêng giữ đúng ranh giới `transcripts`:
    clinician-only.

    Chỉ chứa METADATA. Nội dung chữ nằm ở `transcripts.raw_content`/`content`;
    tệp gốc nằm trên đĩa tại `storage_uri`, ngoài repo và ngoài mọi route tĩnh.
    Append-only như `recordings`: sửa là thêm dòng mới, không UPDATE.
    """

    __tablename__ = "transcript_uploads"
    __table_args__ = (
        Index("ix_transcript_uploads_encounter_id", "encounter_id"),
        # Một transcript có đúng một tệp gốc: tải lên lần nữa là một transcript mới,
        # không đè mất bản đã có (cùng lý lẽ với "nhiều transcript / ca khám" ở BL-011).
        UniqueConstraint("transcript_id", name="uq_transcript_uploads_transcript_id"),
        CheckConstraint("file_kind IN ('txt', 'md', 'docx')", name="file_kind_valid"),
        CheckConstraint("size_bytes > 0", name="size_bytes_positive"),
        # FK ghép: tệp và transcript phải thuộc CÙNG một ca khám. Cùng mẫu với
        # `fk_transcripts_recording_encounter_recordings`; dựa vào
        # `uq_transcripts_id_encounter_id` đã có sẵn.
        ForeignKeyConstraint(
            ["transcript_id", "encounter_id"],
            ["transcripts.id", "transcripts.encounter_id"],
            name="fk_transcript_uploads_transcript_encounter_transcripts",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    encounter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False
    )
    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # Đường dẫn do server sinh, không bao giờ lấy từ tên tệp người dùng gửi lên.
    # BL-046 (xoá PHI) cần cột này để biết tệp nào phải xoá khỏi đĩa.
    storage_uri: Mapped[str] = mapped_column(String(1000), nullable=False)
    # Tên gốc chỉ để HIỂN THỊ khi bác sĩ đối chiếu; đã lấy basename và làm sạch.
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    # MIME do trình duyệt khai — lưu để điều tra, KHÔNG dùng để quyết định parser.
    declared_mime_type: Mapped[str | None] = mapped_column(String(200))
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Note(TimestampMixin, Base):
    __tablename__ = "notes"
    __table_args__ = (
        Index("ix_notes_patient_created_at", "patient_id", "created_at"),
        Index("ix_notes_encounter_created_at", "encounter_id", "created_at"),
        Index("ix_notes_author_status", "author_id", "status"),
        # RESTRICT trên FK signed_by_user_id -> mỗi lần xoá user, Postgres phải
        # quét notes tìm dòng tham chiếu. Không có index thì đó là seq scan.
        Index("ix_notes_signed_by_user_id", "signed_by_user_id"),
        CheckConstraint("note_type IN ('initial', 'follow_up', 'addendum', 'correction')", name="note_type_valid"),
        # Bằng chứng ký duyệt (C1): `approved` <=> có người ký VÀ có thời điểm ký.
        # Viết thành 2 mệnh đề `=` riêng (không gộp AND vào một vế) để khoá cả
        # hai chiều — nếu gộp, chiều "chưa approved mà lại có sẵn chữ ký" sẽ
        # lọt qua vì cả hai vế cùng false.
        CheckConstraint(
            "(status = 'approved') = (signed_by_user_id IS NOT NULL)"
            " AND (status = 'approved') = (signed_at IS NOT NULL)",
            name="signoff_complete",
        ),
        ForeignKeyConstraint(
            ["encounter_id", "patient_id"],
            ["encounters.id", "encounters.patient_id"],
            name="fk_notes_encounter_patient_encounters",
            ondelete="RESTRICT",
        ),
        # Chỉ bác sĩ phụ trách ca khám mới ký được note của ca khám đó.
        # signed_by_user_id nullable -> MATCH SIMPLE bỏ qua khi chưa ký.
        ForeignKeyConstraint(
            ["encounter_id", "signed_by_user_id"],
            ["encounters.id", "encounters.clinician_id"],
            name="fk_notes_encounter_signer_encounters",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_transcript_id", "encounter_id"],
            ["transcripts.id", "transcripts.encounter_id"],
            name="fk_notes_source_transcript_encounter_transcripts",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("patients.id", ondelete="RESTRICT"), nullable=False
    )
    encounter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False
    )
    source_transcript_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transcripts.id", ondelete="RESTRICT")
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    signed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default="initial")
    status: Mapped[NoteStatus] = mapped_column(
        SqlEnum(
            NoteStatus,
            name="note_status",
            create_type=False,
            values_callable=lambda statuses: [status.value for status in statuses],
        ),
        nullable=False,
        server_default=NoteStatus.DRAFT.value,
    )
    subjective: Mapped[str | None] = mapped_column(Text)
    objective: Mapped[str | None] = mapped_column(Text)
    assessment: Mapped[str | None] = mapped_column(Text)
    plan: Mapped[str | None] = mapped_column(Text)
    # Xoá MỀM. `audit_logs.note_id` là FK RESTRICT và mọi note do AI sinh đều có
    # một dòng `agent.run` trỏ vào, nên DELETE thật luôn bị chặn — xem revision
    # 20260813_11. Note đã ký không được mang dấu này (CHECK ở CSDL).
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NoteVersion(Base):
    __tablename__ = "note_versions"
    __table_args__ = (UniqueConstraint("note_id", "version_number", name="uq_note_versions_note_version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    change_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class NoteMissingField(TimestampMixin, Base):
    """Một mục bác sĩ cần tự kiểm vì transcript không nói tới (BL-024 → BL-053)."""

    __tablename__ = "note_missing_fields"
    __table_args__ = (
        UniqueConstraint("note_id", "field", name="uq_note_missing_fields_note_field"),
        Index("ix_note_missing_fields_note_id", "note_id"),
        Index("ix_note_missing_fields_acknowledged_by_user_id", "acknowledged_by_user_id"),
        CheckConstraint("severity IN ('blocking', 'warning')", name="severity_valid"),
        # Hai mệnh đề `=` riêng, không gộp AND — xem `20260813_07`.
        CheckConstraint(
            "(acknowledged_at IS NULL) = (acknowledged_by_user_id IS NULL)",
            name="acknowledgement_complete",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False
    )
    field: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, server_default="warning")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    question_hint: Mapped[str] = mapped_column(Text, nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )


class IcdCode(TimestampMixin, Base):
    __tablename__ = "icd_codes"
    __table_args__ = (Index("ix_icd_codes_code", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    coding_system: Mapped[str] = mapped_column(String(30), nullable=False, server_default="ICD-10")
    code_version: Mapped[str | None] = mapped_column(String(30))


class Icd10EmbeddingSet(TimestampMixin, Base):
    """Một phiên bản immutable của semantic index ICD-10 trong PostgreSQL."""

    __tablename__ = "icd10_embedding_sets"
    __table_args__ = (
        CheckConstraint("status IN ('building', 'failed', 'ready')", name="status_valid"),
        CheckConstraint("NOT active OR status = 'ready'", name="active_requires_ready"),
        CheckConstraint("embedding_dimension = 1024", name="dimension_1024"),
        CheckConstraint("expected_view_count >= 0", name="expected_view_count_nonnegative"),
        CheckConstraint("completed_view_count >= 0", name="completed_view_count_nonnegative"),
        CheckConstraint("attempt_count >= 0", name="attempt_count_nonnegative"),
        Index(
            "uq_icd10_active_embedding_set",
            "active",
            unique=True,
            postgresql_where=text("active = TRUE"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    catalog_version: Mapped[str] = mapped_column(String(64), nullable=False)
    catalog_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(255), nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1024")
    view_builder_version: Mapped[str] = mapped_column(String(64), nullable=False)
    normalization_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="building")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    expected_view_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    completed_view_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Icd10EmbeddingView(TimestampMixin, Base):
    """Một semantic view có thể resume/upsert độc lập trong một embedding set."""

    __tablename__ = "icd10_embedding_views"
    __table_args__ = (
        UniqueConstraint("set_id", "view_key", name="uq_icd10_embedding_views_set_view_key"),
        CheckConstraint("view_type IN ('canonical', 'alias', 'modifier')", name="view_type_valid"),
        CheckConstraint("view_weight > 0 AND view_weight <= 1", name="view_weight_valid"),
        Index("ix_icd10_embedding_views_set_icd", "set_id", "icd_code_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("icd10_embedding_sets.id", ondelete="CASCADE"), nullable=False
    )
    icd_code_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("icd_codes.id", ondelete="RESTRICT"), nullable=False
    )
    view_key: Mapped[str] = mapped_column(String(64), nullable=False)
    view_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    view_weight: Mapped[float] = mapped_column(Float, nullable=False, server_default="1")
    embedding: Mapped[list[float]] = mapped_column(VECTOR(1024), nullable=False)


class NoteIcdSuggestion(TimestampMixin, Base):
    __tablename__ = "note_icd_suggestions"
    __table_args__ = (
        UniqueConstraint("note_id", "icd_code_id", name="uq_note_icd_suggestions_note_icd"),
        Index("ix_note_icd_suggestions_note_id", "note_id"),
        Index("ix_note_icd_suggestions_icd_code_id", "icd_code_id"),
        CheckConstraint("status IN ('suggested', 'accepted', 'rejected')", name="status_valid"),
        CheckConstraint("rank IS NULL OR rank >= 1", name="rank_positive"),
        CheckConstraint(
            "retrieval_mode IN ('hybrid', 'trusted_lexical_exact', 'lexical_only', 'legacy_unknown', 'manual')",
            name="retrieval_mode_valid",
        ),
        CheckConstraint(
            "reliability IN ('standard', 'trusted_exact', 'review_only')",
            name="reliability_valid",
        ),
        CheckConstraint(
            "source IN ('ai_suggested', 'clinician_added')",
            name="source_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False
    )
    icd_code_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("icd_codes.id", ondelete="RESTRICT"), nullable=False
    )
    # Thứ hạng do bước xếp lại quyết định (1 = mã phù hợp nhất). PHẢI dùng cột này
    # để sắp thứ tự, KHÔNG dùng `confidence`: sau khi LLM xếp lại thì điểm của bộ
    # tra không còn khớp thứ tự lâm sàng nữa — xem revision 20260813_09.
    rank: Mapped[int | None] = mapped_column(Integer)
    # Điểm hợp nhất của bộ tra. Giữ lại để đối chiếu và đo, không phải để sắp xếp.
    confidence: Mapped[float | None] = mapped_column(Float)
    rationale: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), nullable=False, server_default="suggested")
    retrieval_mode: Mapped[str] = mapped_column(String(32), nullable=False, server_default="legacy_unknown")
    reliability: Mapped[str] = mapped_column(String(32), nullable=False, server_default="review_only")
    requires_manual_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    source: Mapped[str] = mapped_column(String(32), nullable=False, server_default="ai_suggested")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_note_id_created_at", "note_id", "created_at"),
        Index("ix_audit_logs_actor_user_id_created_at", "actor_user_id", "created_at"),
        Index("ix_audit_logs_target_created_at", "target_type", "target_id", "created_at"),
        # `VARCHAR` + `CHECK` chứ không phải native enum: đúng quy ước của
        # schema này (chỉ `notes.status` được dùng enum native). Danh sách
        # action là thứ còn dài ra theo từng workflow, mà enum native thì thêm
        # được chứ bỏ một giá trị đã thêm thì rất khổ.
        CheckConstraint(
            "action IN (" + ", ".join(f"'{action.value}'" for action in AuditAction) + ")",
            name="action_valid",
        ),
        CheckConstraint(
            "changed_fields IS NULL OR changed_fields <@ ARRAY["
            + ", ".join(f"'{name}'" for name in AUDIT_CHANGED_FIELD_NAMES)
            + "]::text[]",
            name="changed_fields_allowlisted",
        ),
        CheckConstraint(
            "legacy_metadata IS NULL OR legacy_action IS NOT NULL",
            name="legacy_metadata_only_on_legacy_rows",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # RESTRICT chứ không phải SET NULL: SET NULL phát một UPDATE lên
    # `audit_logs`, mà trigger append-only từ chối UPDATE — xoá user sẽ luôn
    # lỗi 55000. Tài khoản vốn dĩ bị vô hiệu hoá bằng `is_active`, không xoá.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    note_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("notes.id", ondelete="RESTRICT"))
    ip_address: Mapped[str] = mapped_column(String(45), nullable=False)
    # Tên *mục* đã sửa, không bao giờ là giá trị — CHECK ở trên ép điều đó.
    changed_fields: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Hai cột đóng băng, chỉ chứa sự kiện có từ trước BL-061 (xem
    # `20260804_05`). Ứng dụng không bao giờ ghi vào đây và API admin không trả
    # chúng ra; CHECK `legacy_metadata_only_on_legacy_rows` chặn dòng mới mượn
    # `legacy_metadata` làm chỗ nhét JSON tự do.
    legacy_action: Mapped[str | None] = mapped_column(String(100))
    legacy_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
