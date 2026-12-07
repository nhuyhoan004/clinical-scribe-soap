import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from src.guardrails.models import GuardrailReason
from src.models.database import (
    AuditAction,
    EncounterStatus,
    IcdSuggestionStatus,
    MissingFieldSeverity,
    UserRole,
)
from src.services.soap_sections import resolve_soap_sections
from src.services.transcripts import MAX_TRANSCRIPT_CHARS


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=5000, description="Tin nhắn từ user")
    # Chỉ gửi MÃ ca khám, không gửi nội dung bệnh án lên: `message` giới hạn
    # 5000 ký tự mà transcript cũng tối đa 5000, nên nhét bệnh án vào câu hỏi
    # thì hoặc vỡ giới hạn, hoặc phải cắt bớt — cắt nội dung lâm sàng trước khi
    # AI đọc là mất đúng đoạn có thể quan trọng nhất. Server tự nạp bối cảnh,
    # và nạp qua đúng hàng rào phân quyền cũ.
    encounter_id: uuid.UUID | None = Field(
        default=None,
        description="Ca khám để trợ lý lấy bối cảnh. Bỏ trống thì hỏi đáp chung, không gắn ca nào.",
    )


class ChatResponse(BaseModel):
    status: Literal["answered", "refused"] = "answered"
    reason_code: GuardrailReason | None = None
    response: str = Field(..., description="Phản hồi từ agent")
    analysis: str = Field(default="", description="Phân tích nội bộ")


# ---- Auth (BL-004) ----------------------------------------------------------


class LoginRequest(BaseModel):
    email: EmailStr
    # Chặn ở mức 1024 để một request khổng lồ không bắt server băm bcrypt trên
    # chuỗi dài vô hạn. Không đặt độ dài tối thiểu ở đây: quy tắc mật khẩu
    # thuộc về lúc tạo tài khoản, còn lúc đăng nhập thì mọi chuỗi sai đều chỉ
    # là "sai mật khẩu".
    password: str = Field(..., min_length=1, max_length=1024)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(..., description="Số giây còn lại của access token")


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1, max_length=4096)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    display_name: str
    role: str
    is_active: bool
    review_profile: Literal["strict", "minimal"] = "strict"
    last_login_at: datetime | None = None


class UpdateMyPreferencesRequest(BaseModel):
    """Tuỳ chọn bác sĩ tự đổi cho tài khoản của chính mình.

    Cố ý KHÔNG nhận `is_active` hay `role`: đổi quyền vẫn là việc của admin.
    """

    model_config = ConfigDict(extra="forbid")

    review_profile: Literal["strict", "minimal"]


class CreateUserRequest(BaseModel):
    email: EmailStr
    display_name: str = Field(..., min_length=1, max_length=200)
    password: str = Field(..., min_length=12, max_length=1024, description="Tối thiểu 12 ký tự")
    role: UserRole = UserRole.CLINICIAN


class UpdateUserRequest(BaseModel):
    """Chỉ đổi trạng thái hoạt động. Đổi email/mật khẩu/vai trò không nằm trong
    phạm vi này — tài khoản sai thì tạo lại, không sửa."""

    is_active: bool


class EncounterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    patient_id: uuid.UUID
    clinician_id: uuid.UUID
    occurred_at: datetime
    encounter_type: str
    status: str

    # Tên để hiển thị, thay cho việc bắt bác sĩ đọc UUID trên màn hình.
    #
    # `patient_name` là PHI (`database_guide.md` mục 8 liệt kê `legal_name`), mà
    # admin chỉ có quyền `R metadata, không PHI` trên `patients` — nên trường này
    # là None với admin. `patient_identifier` là mã hồ sơ (BN-xxxx), không phải PHI,
    # nên vẫn gửi để admin còn đối chiếu được. `clinician_name` là tên nhân viên,
    # không thuộc ranh giới PHI của bệnh nhân.
    patient_identifier: str | None = None
    patient_name: str | None = None
    # `gender` không nằm trong danh sách PHI của database_guide.md mục 6 — gửi
    # cho cả hai vai trò, giống `PatientSummary.gender`.
    patient_gender: str | None = None
    # Tuổi tính từ `date_of_birth`, mà `date_of_birth` LÀ PHI — nên cùng luật với
    # `patient_name`: None với admin, có giá trị với bác sĩ phụ trách.
    patient_age: int | None = None
    # Ngày sinh thô — để giao diện sửa (PATCH /patients/{id}) có sẵn giá trị mà
    # điền vào ô ngày, không phải để hiển thị trực tiếp. Cùng luật PHI như trên.
    patient_date_of_birth: date | None = None
    clinician_name: str | None = None


# ---- Admin analytics (aggregate only, never PHI) ---------------------------


class AdminAnalyticsEncounterCounts(BaseModel):
    total: int = Field(ge=0)
    open: int = Field(ge=0)
    closed: int = Field(ge=0)
    cancelled: int = Field(ge=0)


class AdminAnalyticsFlow(BaseModel):
    encounters: int = Field(ge=0)
    ready_sources: int = Field(ge=0)
    drafted: int = Field(ge=0)
    signed: int = Field(ge=0)


class AdminAnalyticsPipeline(BaseModel):
    total: int = Field(ge=0)
    queued: int = Field(ge=0)
    processing: int = Field(ge=0)
    succeeded: int = Field(ge=0)
    failed: int = Field(ge=0)


class AdminAnalyticsFailureReason(BaseModel):
    code: str
    count: int = Field(ge=0)


class AdminAnalyticsBacklog(BaseModel):
    total_open: int = Field(ge=0)
    under_24h: int = Field(ge=0)
    days_1_2: int = Field(ge=0)
    days_3_7: int = Field(ge=0)
    over_7_days: int = Field(ge=0)


class AdminAnalyticsResponse(BaseModel):
    from_at: datetime
    to_at: datetime
    generated_at: datetime
    encounters: AdminAnalyticsEncounterCounts
    flow: AdminAnalyticsFlow
    pipeline: AdminAnalyticsPipeline
    failure_reasons: list[AdminAnalyticsFailureReason]
    backlog: AdminAnalyticsBacklog


# ---- Patients ---------------------------------------------------------------


class PatientSummary(BaseModel):
    """Một bệnh nhân, đủ để dựng danh sách chọn khi tạo ca khám.

    `legal_name` và `date_of_birth` là PHI (`database_guide.md` mục 8) và admin chỉ
    có quyền `R metadata, không PHI` trên `patients` — nên cả hai là None với admin.
    `patient_identifier` là mã hồ sơ (BN-xxxx), không phải PHI, nên vẫn gửi để admin
    đối chiếu được. Giữ đúng luật đã áp cho `EncounterResponse.patient_name`.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    patient_identifier: str
    gender: str
    legal_name: str | None = None
    date_of_birth: date | None = None

    # True khi `POST /patients` dùng lại một bệnh nhân đã có thay vì tạo mới. Để
    # giao diện nói đúng chuyện đã xảy ra ("đã có sẵn, dùng lại") — không có nó
    # thì gõ trùng tên trông y như tạo mới và người dùng tưởng có hai hồ sơ.
    reused: bool = False


def _reject_future_date_of_birth(value: date | None) -> date | None:
    """Ngày sinh không được ở tương lai — chọn 2028 lúc còn 2026 thì ra tuổi âm.

    Không chặn ngày quá xa trong quá khứ: tuổi thọ con người có ngoại lệ, và
    validate ở đây không phải chỗ đoán "bao xa là hợp lý".
    """
    if value is not None and value > date.today():
        raise ValueError("Ngày sinh không được ở tương lai")
    return value


class CreatePatientRequest(BaseModel):
    """Tạo bệnh nhân từ tên gõ tay, đủ cho luồng "bệnh nhân mới đến khám".

    Chỉ đòi tên. Mã hồ sơ để trống thì máy chủ tự sinh — bắt bác sĩ nghĩ ra mã hồ
    sơ ngay tại quầy là cách chắc chắn tạo ra mã trùng và mã đánh máy sai.
    """

    legal_name: str = Field(..., min_length=1, max_length=300)
    gender: Literal["male", "female", "other", "unknown"] = "unknown"
    date_of_birth: date | None = None
    # Đưa mã có sẵn thì dùng đúng mã đó; đã tồn tại thì trả về hồ sơ cũ.
    patient_identifier: str | None = Field(default=None, max_length=100)

    @field_validator("date_of_birth")
    @classmethod
    def _date_of_birth_not_in_future(cls, value: date | None) -> date | None:
        return _reject_future_date_of_birth(value)


class UpdatePatientRequest(BaseModel):
    """Sửa thông tin bệnh nhân đã gõ sai — từng phần, field không gửi thì giữ nguyên.

    Không có `patient_identifier`: mã hồ sơ là khoá đối chiếu bên ngoài (giấy tờ,
    hệ thống khác), đổi được thì mọi tham chiếu cũ đều sai theo.
    """

    legal_name: str | None = Field(default=None, min_length=1, max_length=300)
    gender: Literal["male", "female", "other", "unknown"] | None = None
    date_of_birth: date | None = None

    @field_validator("date_of_birth")
    @classmethod
    def _date_of_birth_not_in_future(cls, value: date | None) -> date | None:
        return _reject_future_date_of_birth(value)


class PatientVersionItem(BaseModel):
    """Một bản snapshot TRƯỚC một lần sửa — không phải bản hiện tại.

    Hồ sơ y tế không xoá; sửa sai là tạo bản mới đè lên, bản cũ vẫn tra được ở
    đây. `version_number` lớn nhất là bản NGAY TRƯỚC lần sửa gần nhất.
    """

    model_config = ConfigDict(from_attributes=True)

    version_number: int
    legal_name: str | None
    date_of_birth: date | None
    gender: str | None
    change_reason: str | None
    changed_by_user_id: uuid.UUID
    created_at: datetime


# ---- Encounters (BL-010) ----------------------------------------------------


class CreateEncounterRequest(BaseModel):
    patient_id: uuid.UUID
    occurred_at: datetime
    encounter_type: str = Field(..., min_length=1, max_length=100)


class UpdateEncounterRequest(BaseModel):
    """Cập nhật từng phần — field nào không gửi lên thì giữ nguyên.

    Không có `patient_id`/`clinician_id`: một ca khám đã tạo không đổi được
    chủ sở hữu hay bệnh nhân, tương ứng với route chỉ nhận đúng những gì được
    phép sửa.
    """

    occurred_at: datetime | None = None
    encounter_type: str | None = Field(default=None, min_length=1, max_length=100)
    status: EncounterStatus | None = None


# ---- Transcript (BL-011) ----------------------------------------------------


SpeakerRoleValue = Literal["doctor", "patient", "caregiver", "clinician_other", "other", "unknown"]
SpeakerMappingStatus = Literal["not_applicable", "suggested", "needs_review", "confirmed"]
SpeakerIDValue = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$"),
]


class TranscriptSegmentItem(BaseModel):
    segment_id: str
    start_seconds: float
    end_seconds: float
    speaker_id: str
    role: SpeakerRoleValue | None = None
    text: str


class TranscriptSpeakerAssignmentItem(BaseModel):
    speaker_id: str
    suggested_role: SpeakerRoleValue
    confirmed_role: Literal["doctor", "patient"] | None = None
    effective_role: SpeakerRoleValue
    assignment_source: Literal["llm", "fallback", "clinician"]
    evidence_segment_ids: list[str]
    requires_review: bool
    review_status: Literal["suggested", "needs_review", "confirmed"]


class UpdateSpeakerMappingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignments: dict[SpeakerIDValue, Literal["doctor", "patient"]]

    @model_validator(mode="after")
    def _exactly_two_opposite_roles(self) -> "UpdateSpeakerMappingRequest":
        if len(self.assignments) != 2 or set(self.assignments.values()) != {"doctor", "patient"}:
            raise ValueError("Phải gán đúng một bác sĩ và một bệnh nhân")
        return self


class UpdateUtteranceTextRequest(BaseModel):
    """Sửa CHỮ của một lượt thoại. Không nhận mốc thời gian hay vai người nói:
    sửa một từ nghe nhầm không được phép làm lệch đồng hồ audio hay đổi ai đã nói."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=5000)


class TranscriptDiarizationView(BaseModel):
    speaker_mapping: dict[str, SpeakerRoleValue]
    speaker_assignments: list[TranscriptSpeakerAssignmentItem]
    segments: list[TranscriptSegmentItem]


class SpeakerMappingResponse(TranscriptDiarizationView):
    transcript_id: uuid.UUID
    content: str
    processing_status: str
    speaker_mapping_status: SpeakerMappingStatus


class CreateTranscriptRequest(BaseModel):
    raw_content: str = Field(
        ...,
        min_length=1,
        max_length=MAX_TRANSCRIPT_CHARS,
        description="Nội dung thô bác sĩ dán vào, giữ nguyên văn",
    )


class TranscriptResponse(TranscriptDiarizationView):
    """Bản đầy đủ — chỉ bác sĩ phụ trách ca khám đọc được (`raw_content`/`content` là PHI)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    encounter_id: uuid.UUID
    recording_id: uuid.UUID | None
    source: str
    raw_content: str | None
    content: str
    normalizer_version: str
    language: str
    processing_status: str
    speaker_mapping_status: SpeakerMappingStatus
    created_at: datetime
    speaker_mapping: dict[str, SpeakerRoleValue] = Field(default_factory=dict)
    speaker_assignments: list[TranscriptSpeakerAssignmentItem] = Field(default_factory=list)
    segments: list[TranscriptSegmentItem] = Field(default_factory=list)
    # BL-012: có mặt khi transcript này đến từ một tệp tải lên. Chỉ metadata, để bác
    # sĩ đối chiếu được với bản gốc; `None` với transcript dán tay.
    upload: "TranscriptUploadMetadata | None" = None


class TranscriptSummary(BaseModel):
    """Bản rút gọn cho danh sách — không kèm nội dung."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    encounter_id: uuid.UUID
    source: str
    processing_status: str
    speaker_mapping_status: SpeakerMappingStatus
    character_count: int
    created_at: datetime


# ---- Upload transcript dạng tệp (BL-012) ------------------------------------


class TranscriptUploadMetadata(BaseModel):
    """Metadata của tệp gốc đã giữ lại. KHÔNG chứa nội dung tệp.

    `storage_uri` cố tình không có mặt: đường dẫn trên đĩa của máy chủ không phải
    việc của trình duyệt, và để nó ra ngoài là mời người ta thử đoán đường dẫn khác.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str
    file_kind: Literal["txt", "md", "docx"]
    size_bytes: int
    checksum_sha256: str
    created_at: datetime


class TranscriptUploadResponse(BaseModel):
    """Kết quả tải tệp lên: transcript đã lưu + nội dung để bác sĩ rà soát.

    `review_status` luôn là `pending_review`: máy chủ KHÔNG tự chạy agent sau khi
    tải lên. Trường này để giao diện nói rõ với bác sĩ rằng còn một bước rà soát
    nữa mới tới AI, chứ không phải một cờ trạng thái sẽ đổi giá trị sau này.
    """

    transcript_id: uuid.UUID
    encounter_id: uuid.UUID
    detected_type: Literal["txt", "md", "docx"]
    # Nội dung đã chuẩn hoá (BL-014) — đúng chuỗi mà `GET /transcripts/{id}` trả về,
    # để giao diện đổ thẳng vào ô soạn thảo mà không phải gọi thêm một lượt.
    content: str
    character_count: int
    processing_status: str
    review_status: Literal["pending_review"] = "pending_review"
    upload: TranscriptUploadMetadata


# ---- Tải ghi âm buổi khám, phiên âm bằng STT (BL-013) -----------------------


class RecordingUploadMetadata(BaseModel):
    """Metadata của tệp ghi âm gốc đã giữ lại. KHÔNG chứa nội dung tệp.

    `storage_uri` cố tình không có mặt, cùng lý do với `TranscriptUploadMetadata`.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str | None
    mime_type: str | None
    size_bytes: int | None
    duration_seconds: int | None
    duration_ms: int | None
    transcription_model: str | None
    checksum_sha256: str | None
    created_at: datetime


class RecordingUploadResponse(BaseModel):
    """Durable recording accepted; final STT continues outside the request."""

    recording_id: uuid.UUID
    job_id: uuid.UUID
    encounter_id: uuid.UUID
    status: Literal["queued"] = "queued"
    recording: RecordingUploadMetadata


class TranscriptWordItem(BaseModel):
    word_id: str
    ordinal: int
    text: str
    start_ms: int
    end_ms: int
    speaker_cluster_ids: list[str]
    attribution_status: Literal["attributed", "ambiguous", "overlap", "unknown"]


class TranscriptUtteranceItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    utterance_id: str
    ordinal: int
    text: str
    start_ms: int
    end_ms: int
    speaker_cluster_id: str | None
    role: SpeakerRoleValue
    attribution_status: Literal["attributed", "ambiguous", "overlap", "unknown"]


class RecordingTranscriptionResponse(BaseModel):
    recording_id: uuid.UUID
    job_id: uuid.UUID
    status: Literal["queued", "processing", "succeeded", "failed"]
    error_code: str | None = None
    transcript_id: uuid.UUID | None = None
    content: str | None = None
    character_count: int = 0
    speaker_mapping: dict[str, SpeakerRoleValue] = Field(default_factory=dict)
    words: list[TranscriptWordItem] = Field(default_factory=list)
    utterances: list[TranscriptUtteranceItem] = Field(default_factory=list)


# ---- Banner bản nháp (BL-043) -----------------------------------------------


class NoteBanner(BaseModel):
    """Dải cảnh báo trạng thái ở đầu màn hình review note. Không chứa PHI."""

    state: Literal["draft", "approved"] = Field(description="Trạng thái do server quyết định, frontend không tự suy")
    label: str = Field(description="Nhãn ngắn cho chip trạng thái, ví dụ BẢN NHÁP")
    headline: str = Field(description="Dòng cảnh báo chính")
    detail: str = Field(description="Dòng giải thích phụ dưới cảnh báo chính")
    severity: Literal["warning", "info"] = Field(description="Gợi ý mức độ để chọn màu/icon")
    requires_review: bool = Field(description="True khi bác sĩ còn phải rà soát trước khi ký")
    # C1: banner bản nháp là bắt buộc, không được phép tắt.
    dismissible: Literal[False] = False
    signed_at: datetime | None = Field(default=None, description="Chỉ có khi note đã ký")
    signed_by_display_name: str | None = Field(default=None, description="Tên bác sĩ đã ký, chỉ có khi note đã ký")


class NoteDisclaimerResponse(BaseModel):
    """Mẫu banner cho cả hai trạng thái, không gắn với note cụ thể nào."""

    draft: NoteBanner
    approved: NoteBanner


# ---- Editor SOAP 4 khối (BL-050) ---------------------------------------------

MAX_SOAP_BLOCK_CHARS = 20000


class SoapSection(BaseModel):
    """Một khối SOAP kèm quyết định hiển thị của server (BL-041)."""

    key: Literal["subjective", "objective", "assessment", "plan"]
    initial: str
    title: str
    subtitle: str
    content: str | None
    is_recorded: bool
    placeholder: str | None = Field(description="Nhãn thay cho nội dung khi khối rỗng")
    placeholder_detail: str | None = Field(description="Câu nhắc rằng rỗng không có nghĩa là bình thường")


class NoteVersionItem(BaseModel):
    """Một bản snapshot TRƯỚC một lần sửa hoặc ký duyệt — không phải bản hiện tại.

    Ghi ở mỗi lần `PATCH /notes/{id}` (BL-050) và ở lúc ký (BL-055) — cùng bảng
    `note_versions`, khác nhau ở `change_reason`.
    """

    version_number: int
    subjective: str | None
    objective: str | None
    assessment: str | None
    plan: str | None
    status: str
    note_type: str
    change_reason: str | None
    created_by_user_id: uuid.UUID
    created_at: datetime


class NoteDetail(BaseModel):
    """Nội dung SOAP đầy đủ cho `SoapEditor` — chỉ bác sĩ phụ trách đọc được (PHI)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    encounter_id: uuid.UUID
    status: str
    subjective: str | None
    objective: str | None
    assessment: str | None
    plan: str | None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def sections(self) -> list[SoapSection]:
        """Bốn khối theo thứ tự S-O-A-P, khối rỗng mang nhãn "Chưa ghi nhận" (BL-041)."""
        return [
            SoapSection(**vars(section))
            for section in resolve_soap_sections(
                subjective=self.subjective,
                objective=self.objective,
                assessment=self.assessment,
                plan=self.plan,
            )
        ]

    @computed_field
    @property
    def unrecorded_count(self) -> int:
        """Số khối chưa ghi nhận — dialog ký duyệt nhắc tới đúng con số này."""
        return sum(1 for section in self.sections if not section.is_recorded)


# ---- Câu SOAP -> nguồn transcript (BL-051) -----------------------------------


class NoteSourceMapItem(BaseModel):
    """Một câu trong khối SOAP, kèm các fact đã góp phần tạo ra nó."""

    text: str
    fact_ids: list[str]


class NoteSourceEvidenceItem(BaseModel):
    """Một lượt thoại nguồn cho một fact — có thể nhiều lượt cho một fact."""

    turn_index: int
    quote: str


class NoteSourceTurnItem(BaseModel):
    """Một lượt thoại trong transcript, theo đúng cách chia lượt lúc trích xuất.

    KHÔNG dùng lại phân tách lượt tự suy luận ở frontend (`speakers.ts`) — chỗ đó
    cố tình là suy đoán tạm thời, còn `turn_index` ở đây phải khớp chính xác với
    `evidence.turn_index` đã lưu, nếu không highlight sẽ trỏ sai lượt.
    """

    turn_index: int
    speaker: Literal["doctor", "patient"]
    text: str


class NoteSourceAudioItem(BaseModel):
    """Khoảng thời gian audio gốc ứng với một lượt thoại canonical."""

    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    attribution_status: Literal["attributed", "ambiguous", "overlap", "unknown"]


class NoteSourceFactReview(BaseModel):
    """Trạng thái rà soát của một dữ kiện đã được đưa vào bản nháp.

    Chỉ có nội dung ở đây khi note sinh dưới profile `minimal`: profile `strict`
    giữ nguyên hành vi cũ là loại hẳn dữ kiện cần rà soát ra khỏi bản nháp, nên
    không có gì để đánh dấu trên câu SOAP.
    """

    review_status: Literal["accepted", "warning_review"]
    review_issue_types: list[str] = Field(default_factory=list)


class NoteSourceMap(BaseModel):
    """Bản đồ câu SOAP -> dữ kiện nguồn, dựng từ snapshot v1 của note (BL-051).

    `available=False` khi note không có snapshot có cấu trúc (sinh trước khi
    BL-051 tồn tại, hoặc note tạo tay) — giao diện phải ẩn hẳn tương tác "xem
    nguồn" thay vì hiện bảng trống.
    """

    available: bool
    sections: dict[str, list[NoteSourceMapItem]] = Field(default_factory=dict)
    evidence: dict[str, list[NoteSourceEvidenceItem]] = Field(default_factory=dict)
    turns: list[NoteSourceTurnItem] = Field(default_factory=list)
    recording_id: uuid.UUID | None = Field(
        default=None,
        description="Audio gốc của transcript đã sinh note; null với transcript dán/tải văn bản",
    )
    turn_audio: dict[int, NoteSourceAudioItem] = Field(
        default_factory=dict,
        description="Mốc audio code-owned theo turn_index để bác sĩ phát đúng bằng chứng",
    )
    review_profile: Literal["strict", "minimal"] = Field(
        default="strict",
        description="Profile đã sinh ra note này; note cũ không ghi khoá này nên mặc định 'strict'",
    )
    fact_review: dict[str, NoteSourceFactReview] = Field(
        default_factory=dict,
        description="Dữ kiện nào trong bản nháp còn cần rà soát; rỗng với profile 'strict'",
    )


class UpdateNoteContentRequest(BaseModel):
    """Sửa từng khối SOAP độc lập — field nào không gửi lên thì giữ nguyên.

    Không có `status`: chuyển trạng thái là hành vi ký duyệt (BL-055), không
    phải một field chỉnh sửa nội dung.
    """

    subjective: str | None = Field(default=None, max_length=MAX_SOAP_BLOCK_CHARS)
    objective: str | None = Field(default=None, max_length=MAX_SOAP_BLOCK_CHARS)
    assessment: str | None = Field(default=None, max_length=MAX_SOAP_BLOCK_CHARS)
    plan: str | None = Field(default=None, max_length=MAX_SOAP_BLOCK_CHARS)


# ---- Sinh note từ transcript bằng AI (BL-016) --------------------------------


class GenerateNoteRequest(BaseModel):
    """Không truyền `transcript_id` thì lấy transcript mới nhất của ca khám."""

    transcript_id: uuid.UUID | None = None
    force: bool = Field(
        default=False,
        description="Chạy lại agent và tạo note mới kể cả khi transcript này đã có bản nháp",
    )


class ClarificationQuestionItem(BaseModel):
    """Câu hỏi agent cần bác sĩ trả lời trước khi dựng được note."""

    field: str
    question: str


class GenerateNoteResponse(BaseModel):
    """Luôn trả HTTP 200 khi pipeline chạy xong; đọc `status` để biết kết quả.

    Ba nhánh của `status` không phải ba mã HTTP vì endpoint này không thuần tuý
    là "tạo tài nguyên" — nó là "chạy agent rồi báo lại đã ra gì".
    """

    status: Literal["created", "needs_clarification", "already_exists", "policy_review_required"]
    reason_code: GuardrailReason | None = None
    note: NoteDetail | None = None
    icd_suggestion_count: int = 0
    missing_field_count: int = Field(default=0, description="Số mục checklist chờ bác sĩ kiểm (BL-053)")
    clarification_questions: list[ClarificationQuestionItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---- Checklist trường còn thiếu (BL-053) -------------------------------------


class MissingFieldItem(BaseModel):
    """Một mục bác sĩ phải tự kiểm. `reason` trích từ transcript nên là PHI."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    field: str
    severity: MissingFieldSeverity
    reason: str
    question_hint: str
    acknowledged_at: datetime | None
    acknowledged_by_user_id: uuid.UUID | None

    @computed_field
    @property
    def is_acknowledged(self) -> bool:
        return self.acknowledged_at is not None


class MissingFieldChecklist(BaseModel):
    """Kèm bộ đếm để frontend không tự suy điều kiện bật nút ký."""

    items: list[MissingFieldItem]
    acknowledged_count: int
    pending_count: int
    all_acknowledged: bool = Field(description="False khi còn mục chưa kiểm — server quyết định")


# ---- Duyệt từng mã ICD (BL-054) ----------------------------------------------


class IcdSuggestionItem(BaseModel):
    """Một gợi ý ICD kèm quyết định của bác sĩ. `rationale` trích từ note nên là PHI."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    description: str
    rank: int | None = Field(ge=1)
    confidence: float | None
    rationale: str | None
    status: IcdSuggestionStatus
    retrieval_mode: Literal["hybrid", "trusted_lexical_exact", "lexical_only", "legacy_unknown", "manual"]
    reliability: Literal["standard", "trusted_exact", "review_only"]
    requires_manual_confirmation: bool
    icd_automation_eligible: bool
    # BL-023: phân biệt mã AI tra ra với mã bác sĩ tự gõ — không thì lẫn vào
    # số đo precision/recall của bộ truy xuất, và mất dấu vết cho grounding.
    source: Literal["ai_suggested", "clinician_added"]
    # Wireframe mục 2: mọi mã ICD đều là tham khảo, không được bỏ nhãn này.
    is_reference_only: Literal[True] = True


class AddIcdSuggestionRequest(BaseModel):
    """Bác sĩ tự thêm một mã đã biết trước, thay vì chờ AI tra ra."""

    code: str = Field(min_length=1)


class IcdSuggestionList(BaseModel):
    """Kèm sẵn bộ đếm để frontend không phải tự suy điều kiện bật nút ký."""

    items: list[IcdSuggestionItem]
    accepted_count: int
    rejected_count: int
    pending_count: int
    all_reviewed: bool = Field(description="False khi còn mã `suggested` — server quyết định, không phải frontend")
    icd_retrieval_status: Literal["ready", "degraded", "unavailable"]
    icd_retrieval_mode: Literal["hybrid", "trusted_lexical_exact", "lexical_only", "none"]
    icd_suggestions_available: bool
    icd_requires_review: bool = True
    icd_automation_eligible: bool


class IcdSuggestionDecisionRequest(BaseModel):
    """Chỉ nhận hai giá trị bác sĩ được phép đặt; `suggested` là của AI."""

    decision: Literal[IcdSuggestionStatus.ACCEPTED, IcdSuggestionStatus.REJECTED]


# ---- Từ điển ICD (BL-023) -----------------------------------------------------


class IcdCatalogChapter(BaseModel):
    chapter_number: str
    chapter_name_vi: str
    code_count: int


class IcdCatalogBlock(BaseModel):
    block_code_range: str
    block_name_vi: str
    code_count: int


class IcdCatalogNode(BaseModel):
    """Một dòng trong cây hoặc kết quả tìm kiếm — đủ để hiện một hàng, chưa phải
    chi tiết đầy đủ (xem `IcdCatalogDetail`)."""

    model_config = ConfigDict(from_attributes=True)

    code: str
    name_vi: str
    name_en: str
    record_type: Literal["three_character_group", "detailed_code"]
    level: int
    not_allowed_as_primary: bool | None
    discouraged_as_primary: bool | None
    requires_more_specific_code: bool | None
    mortality_only: bool | None
    female_specific: bool | None
    male_specific: bool | None


class IcdCatalogDetail(IcdCatalogNode):
    """Chi tiết đầy đủ một mã — khung bên phải của từ điển và
    `GET /icd/codes/{code}`."""

    parent_code: str | None
    parent_name_vi: str
    block_name_vi: str
    chapter_number: str
    chapter_name_vi: str
    block_code_range: str
    aliases_vi: list[str]
    additional_coding_guidance_vi: str | None
    additional_coding_guidance_en: str | None
    coding_instructions: list[str]
    neutral_guidance: list[str]


class IcdCatalogSearchResult(BaseModel):
    """`total` phục vụ phân trang phía server — 15,8k mã không render phẳng
    được ở client."""

    items: list[IcdCatalogNode]
    total: int


# ---- Ký duyệt note (BL-055) --------------------------------------------------


class SignNoteRequest(BaseModel):
    """Hai ô tick của dialog ký duyệt (wireframe mục 4.4).

    Đây là lời xác nhận đã rà soát danh sách. Mã còn `suggested` sẽ được server
    chuyển thành `rejected` trong cùng transaction ký.
    """

    reviewed_content: bool = Field(description="Đã kiểm nội dung SOAP và các mục 'Chưa ghi nhận'")
    reviewed_icd: bool = Field(description="Đã rà soát ICD; mã không chọn mặc định bị bỏ khi ký")


class NoteSignoffResponse(BaseModel):
    """Đủ dữ liệu dựng màn hình 'note đã ký' (wireframe mục 4.5) trong một lượt gọi."""

    note: NoteDetail
    banner: NoteBanner
    version_number: int = Field(description="Số hiệu phiên bản ghi lại lúc ký")
    encounter_status: EncounterStatus = Field(
        description="Trạng thái ca khám SAU khi ký — ký xong thì ca khám tự đóng, trừ khi nó đã đóng/huỷ từ trước"
    )


# ---- Sinh bản nháp SOAP từ transcript ----------------------------------------


class SoapDraftItem(BaseModel):
    """Một dòng SOAP kèm dữ kiện làm căn cứ.

    `fact_ids` là thứ giữ cho bản nháp có thể kiểm chứng: mỗi câu phải trỏ về
    dữ kiện đã trích từ transcript, nên bác sĩ soát được câu nào dựa vào đâu.
    """

    text: str
    fact_ids: list[str]
    subsection: str | None = None


class SoapDraftIcdSuggestion(BaseModel):
    code: str
    title: str
    rank: int
    retrieval_score: float
    retriever: str
    assessment_fact_id: str
    retrieval_mode: Literal["hybrid", "trusted_lexical_exact", "lexical_only"] = "hybrid"
    reliability: Literal["standard", "trusted_exact", "review_only"] = "standard"
    requires_manual_confirmation: bool = True


class SoapDraftMissingField(BaseModel):
    field: str
    severity: str
    reason: str
    question_hint: str


class SoapDraftResponse(BaseModel):
    """Kết quả chạy workflow lâm sàng trên bản ghi mới nhất của ca khám."""

    transcript_id: uuid.UUID
    workflow_status: str

    subjective: list[SoapDraftItem]
    objective: list[SoapDraftItem]
    assessment: list[SoapDraftItem]
    plan: list[SoapDraftItem]
    disclaimer: str
    template_id: str | None = None
    template_version: str | None = None
    generation_mode: str | None = None
    few_shot_example_ids: list[str] = Field(default_factory=list)
    retrieval_mode: str = "not_run"
    render_warnings: list[str] = Field(default_factory=list)

    icd_status: str
    icd_error: str | None = None
    icd_retrieval_mode: str = "none"
    icd_suggestions_available: bool = False
    icd_requires_review: bool = True
    icd_automation_eligible: bool = False
    icd_suggestions: list[SoapDraftIcdSuggestion] = Field(default_factory=list)

    # Chỗ workflow thấy thiếu dữ kiện. `blocking` nghĩa là chưa nên ký.
    missing_fields: list[SoapDraftMissingField] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    has_blocking_missing_fields: bool = False
    errors: list[str] = Field(default_factory=list)


class AuditLogResponse(BaseModel):
    """PHI-free view exposed only to administrators.

    `changed_fields` liệt kê *tên mục* đã sửa, không phải nội dung — admin trả
    lời được "bác sĩ sửa mục nào" mà vẫn không đọc được bệnh án. Cột
    `legacy_metadata` cố ý không có mặt ở đây: nó chỉ chứa dữ liệu tự do có từ
    trước BL-061 và không nằm trong ranh giới PHI-free này.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    action: AuditAction
    target_type: str
    target_id: uuid.UUID
    note_id: uuid.UUID | None
    ip_address: str
    changed_fields: list[str] | None
    payload_hash: str
    created_at: datetime
