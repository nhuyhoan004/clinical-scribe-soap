/* lib/types.ts — hình dạng dữ liệu backend trả về.
 * ============================================================================
 *
 * Các kiểu ở đây khớp `src/models/schemas.py`. UUID và datetime đều là chuỗi
 * sau khi qua JSON, nên khai báo `string` chứ không cố dựng kiểu riêng.
 */

export type Role = "clinician" | "admin" | string;

export type User = {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  /** Mức độ chặt của việc rà soát bản nháp. Chỉ áp dụng cho bản nháp SINH RA SAU
   *  khi đổi — note đã có giữ nguyên profile lúc nó được tạo. */
  review_profile: "strict" | "minimal";
  last_login_at: string | null;
};

export type Tokens = {
  access_token: string;
  refresh_token: string;
  token_type?: string;
  expires_in?: number;
};

export type EncounterStatus = "open" | "closed" | "cancelled" | string;

export type Encounter = {
  id: string;
  patient_id: string;
  clinician_id: string;
  occurred_at: string;
  encounter_type: string;
  status: EncounterStatus;
  /** Mã hồ sơ bệnh nhân (BN-xxxx). Không phải PHI nên admin cũng nhận được. */
  patient_identifier: string | null;
  /** Tên bệnh nhân — PHI, chỉ có với bác sĩ phụ trách; admin luôn nhận null. */
  patient_name: string | null;
  /** Không phải PHI — cả bác sĩ và admin đều nhận được. */
  patient_gender: string | null;
  /** Tính từ ngày sinh (PHI) — chỉ có với bác sĩ phụ trách; admin luôn nhận null. */
  patient_age: number | null;
  /** Ngày sinh thô (PHI) — để điền sẵn vào form sửa, không phải để hiển thị trực tiếp. */
  patient_date_of_birth: string | null;
  clinician_name: string | null;
};

/** Số liệu vận hành tổng hợp dành cho admin; không chứa PHI hay nội dung bệnh án. */
export type AdminAnalytics = {
  from_at: string;
  to_at: string;
  generated_at: string;
  encounters: {
    total: number;
    open: number;
    closed: number;
    cancelled: number;
  };
  flow: {
    encounters: number;
    ready_sources: number;
    drafted: number;
    signed: number;
  };
  pipeline: {
    total: number;
    queued: number;
    processing: number;
    succeeded: number;
    failed: number;
  };
  failure_reasons: { code: string; count: number }[];
  backlog: {
    total_open: number;
    under_24h: number;
    days_1_2: number;
    days_3_7: number;
    over_7_days: number;
  };
};

/** Một bệnh nhân trong danh sách chọn khi tạo ca khám (`GET /patients`). */
export type Patient = {
  id: string;
  /** Mã hồ sơ (BN-xxxx). Không phải PHI nên admin cũng nhận được. */
  patient_identifier: string;
  gender: string;
  /** PHI — admin luôn nhận null, xem `PatientSummary` phía backend. */
  legal_name: string | null;
  date_of_birth: string | null;
  /** `POST /patients` dùng lại hồ sơ đã có thay vì tạo mới. */
  reused?: boolean;
};

/** Bản rút gọn cho danh sách — không kèm nội dung. */
export type TranscriptSummary = {
  id: string;
  encounter_id: string;
  source: string;
  processing_status: string;
  character_count: number;
  created_at: string;
};

/** Metadata tệp gốc đã tải lên (BL-012). Không chứa nội dung tệp. */
export type TranscriptUploadMetadata = {
  id: string;
  original_filename: string;
  file_kind: "txt" | "md" | "docx";
  size_bytes: number;
  checksum_sha256: string;
  created_at: string;
};

/** Kết quả POST /encounters/{id}/transcripts/upload. */
export type TranscriptUploadResult = {
  transcript_id: string;
  encounter_id: string;
  detected_type: "txt" | "md" | "docx";
  content: string;
  character_count: number;
  processing_status: string;
  /** Luôn là "pending_review": máy chủ không tự chạy trợ lý sau khi tải lên. */
  review_status: "pending_review";
  upload: TranscriptUploadMetadata;
};

export type RecordingUploadMetadata = {
  id: string;
  original_filename: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  checksum_sha256: string | null;
  duration_seconds: number | null;
  duration_ms: number | null;
  transcription_model: string | null;
  created_at: string;
};

/** Kết quả POST /encounters/{id}/recordings: máy chủ đã nhận và xếp job bền vững. */
export type RecordingUploadResult = {
  recording_id: string;
  job_id: string;
  encounter_id: string;
  status: "queued";
  recording: RecordingUploadMetadata;
};

export type TranscriptWord = {
  word_id: string;
  ordinal: number;
  text: string;
  start_ms: number;
  end_ms: number;
  speaker_cluster_ids: string[];
  attribution_status: "attributed" | "ambiguous" | "overlap" | "unknown";
};

export type TranscriptUtterance = {
  utterance_id: string;
  ordinal: number;
  text: string;
  start_ms: number;
  end_ms: number;
  speaker_cluster_id: string | null;
  role: "doctor" | "patient" | "caregiver" | "clinician_other" | "other" | "unknown";
  attribution_status: "attributed" | "ambiguous" | "overlap" | "unknown";
};

export type RecordingTranscriptionResult = {
  recording_id: string;
  job_id: string;
  status: "queued" | "processing" | "succeeded" | "failed";
  error_code: string | null;
  transcript_id: string | null;
  content: string | null;
  character_count: number;
  speaker_mapping: Record<string, TranscriptUtterance["role"]>;
  words: TranscriptWord[];
  utterances: TranscriptUtterance[];
};

/** Bản đầy đủ — chỉ bác sĩ phụ trách ca khám đọc được (`content` là PHI). */
export type TranscriptDetail = {
  id: string;
  encounter_id: string;
  recording_id: string | null;
  source: string;
  raw_content: string | null;
  content: string;
  normalizer_version: string;
  language: string;
  processing_status: string;
  created_at: string;
  /** Có mặt khi transcript đến từ tệp tải lên; null với transcript dán tay. */
  upload: TranscriptUploadMetadata | null;
};

export type SoapSubsection =
  | "chief_complaint"
  | "history_of_present_illness"
  | "past_medical_history"
  | "medications"
  | "allergies"
  | "social_history"
  | "review_of_systems"
  | "vital_signs"
  | "physical_exam"
  | "results"
  | "clinical_assessment"
  | "treatment"
  | "additional_testing"
  | "follow_up"
  | "general";

export type SoapDraftItem = {
  text: string;
  fact_ids: string[];
  subsection?: SoapSubsection | null;
};

export type SoapDraftIcdSuggestion = {
  code: string;
  title: string;
  rank: number;
  retrieval_score: number;
  retriever: string;
  assessment_fact_id: string;
  retrieval_mode: "hybrid" | "trusted_lexical_exact" | "lexical_only";
  reliability: "standard" | "trusted_exact" | "review_only";
  requires_manual_confirmation: boolean;
};

export type SoapDraftMissingField = {
  field: string;
  severity: string;
  reason: string;
  question_hint: string;
};

export type SoapDraftResponse = {
  transcript_id: string;
  workflow_status: string;
  subjective: SoapDraftItem[];
  objective: SoapDraftItem[];
  assessment: SoapDraftItem[];
  plan: SoapDraftItem[];
  disclaimer: string;
  template_id: string | null;
  template_version: string | null;
  generation_mode: string | null;
  few_shot_example_ids: string[];
  retrieval_mode: string;
  render_warnings: string[];
  icd_status: string;
  icd_error: string | null;
  icd_retrieval_mode: "hybrid" | "trusted_lexical_exact" | "lexical_only" | "none";
  icd_suggestions_available: boolean;
  icd_requires_review: boolean;
  icd_automation_eligible: boolean;
  icd_suggestions: SoapDraftIcdSuggestion[];
  missing_fields: SoapDraftMissingField[];
  clarification_questions: string[];
  has_blocking_missing_fields: boolean;
  errors: string[];
};

export type AuditLog = {
  id: string;
  actor_user_id: string | null;
  action: string;
  target_type: string;
  target_id: string;
  note_id: string | null;
  ip_address: string;
  changed_fields: string[] | null;
  payload_hash: string;
  created_at: string;
};

export type ChatResponse = {
  response: string;
  analysis: string;
  status: "answered" | "refused";
  reason_code: GuardrailReason | null;
};

export type GuardrailReason =
  | "out_of_scope"
  | "diagnosis_or_treatment"
  | "prompt_injection"
  | "unsafe_request"
  | "guardrail_unavailable"
  | "output_not_grounded";

/** Lỗi hiện lên giao diện: `status` 0 nghĩa là không gọi được tới máy chủ. */
export type ApiError = {
  status: number;
  message: string;
};

/* ---- Note đã lưu trên máy chủ (BL-016, BL-053, BL-054, BL-055) --------------
 *
 * Khác `SoapDraftResponse`: bản nháp ở đây ĐƯỢC LƯU, có id, sửa được, ký được.
 */

/** Một khối SOAP kèm quyết định hiển thị của server (BL-041). */
export type SoapSectionDetail = {
  key: "subjective" | "objective" | "assessment" | "plan";
  initial: string;
  title: string;
  subtitle: string;
  content: string | null;
  /** false = bản ghi không hề nhắc tới mục này — KHÁC với "bác sĩ chưa gõ". */
  is_recorded: boolean;
  placeholder: string | null;
  placeholder_detail: string | null;
};

/** Một bản snapshot TRƯỚC một lần sửa hoặc ký — không phải bản hiện tại. */
export type NoteVersionItem = {
  version_number: number;
  subjective: string | null;
  objective: string | null;
  assessment: string | null;
  plan: string | null;
  status: string;
  note_type: string;
  change_reason: string | null;
  created_by_user_id: string;
  created_at: string;
};

/** Một bản snapshot TRƯỚC một lần sửa thông tin bệnh nhân — không phải bản hiện tại. */
export type PatientVersionItem = {
  version_number: number;
  legal_name: string | null;
  date_of_birth: string | null;
  gender: string | null;
  change_reason: string | null;
  changed_by_user_id: string;
  created_at: string;
};

export type NoteDetail = {
  id: string;
  encounter_id: string;
  status: "draft" | "approved" | string;
  subjective: string | null;
  objective: string | null;
  assessment: string | null;
  plan: string | null;
  created_at: string;
  updated_at: string;
  sections: SoapSectionDetail[];
  unrecorded_count: number;
};

export type GenerateNoteResponse = {
  status: "created" | "needs_clarification" | "already_exists" | "policy_review_required";
  reason_code: GuardrailReason | null;
  note: NoteDetail | null;
  icd_suggestion_count: number;
  missing_field_count: number;
  clarification_questions: { field: string; question: string }[];
  warnings: string[];
};

/** Một câu trong khối SOAP, kèm các fact đã góp phần tạo ra nó (BL-051). */
export type NoteSourceMapItem = {
  text: string;
  fact_ids: string[];
};

/** Một lượt thoại nguồn cho một fact — có thể nhiều lượt cho một fact. */
export type NoteSourceEvidenceItem = {
  turn_index: number;
  quote: string;
};

/** Một lượt thoại transcript theo đúng cách chia lượt của backend lúc trích xuất —
 * KHÔNG phải kết quả suy luận riêng của `parseTranscript()` ở frontend. */
export type NoteSourceTurnItem = {
  turn_index: number;
  speaker: "doctor" | "patient";
  text: string;
};

export type NoteSourceAudioItem = {
  start_ms: number;
  end_ms: number;
  attribution_status: "attributed" | "ambiguous" | "overlap" | "unknown";
};

/** Bản đồ câu SOAP -> dữ kiện nguồn. `available=false` khi note không có
 * snapshot có cấu trúc (sinh trước BL-051, hoặc tạo tay) — ẩn hẳn tương tác. */
export type NoteSourceMap = {
  available: boolean;
  sections: Partial<Record<"subjective" | "objective" | "assessment" | "plan", NoteSourceMapItem[]>>;
  evidence: Record<string, NoteSourceEvidenceItem[]>;
  turns: NoteSourceTurnItem[];
  recording_id: string | null;
  turn_audio: Record<number, NoteSourceAudioItem>;
  /** Profile đã SINH RA note này, không phải cấu hình hiện tại của máy chủ. */
  review_profile: "strict" | "minimal";
  /** Dữ kiện nào trong bản nháp còn cần bác sĩ rà soát. Rỗng với profile `strict`,
   *  vì ở đó chúng đã bị giữ ngoài bản nháp và nằm trong checklist. */
  fact_review: Record<string, NoteSourceFactReview>;
};

export type NoteSourceFactReview = {
  review_status: "accepted" | "warning_review";
  review_issue_types: string[];
};

export type MissingFieldItem = {
  id: string;
  field: string;
  severity: string;
  reason: string;
  question_hint: string;
  acknowledged_at: string | null;
  acknowledged_by_user_id: string | null;
  is_acknowledged: boolean;
};

export type MissingFieldChecklist = {
  items: MissingFieldItem[];
  acknowledged_count: number;
  pending_count: number;
  all_acknowledged: boolean;
};

export type IcdSuggestionItem = {
  id: string;
  code: string;
  description: string;
  rank: number | null;
  confidence: number | null;
  rationale: string | null;
  status: string;
  is_reference_only: boolean;
  retrieval_mode: "hybrid" | "trusted_lexical_exact" | "lexical_only" | "legacy_unknown" | "manual";
  reliability: "standard" | "trusted_exact" | "review_only";
  requires_manual_confirmation: boolean;
  icd_automation_eligible: boolean;
  source: "ai_suggested" | "clinician_added";
};

export type IcdSuggestionList = {
  items: IcdSuggestionItem[];
  pending_count?: number;
  accepted_count?: number;
  rejected_count?: number;
  all_reviewed?: boolean;
  icd_retrieval_status: "ready" | "degraded" | "unavailable";
  icd_retrieval_mode: "hybrid" | "trusted_lexical_exact" | "lexical_only" | "none";
  icd_suggestions_available: boolean;
  icd_requires_review: boolean;
  icd_automation_eligible: boolean;
};

export type IcdCatalogChapter = {
  chapter_number: string;
  chapter_name_vi: string;
  code_count: number;
};

export type IcdCatalogBlock = {
  block_code_range: string;
  block_name_vi: string;
  code_count: number;
};

export type IcdCatalogNode = {
  code: string;
  name_vi: string;
  name_en: string;
  record_type: "three_character_group" | "detailed_code";
  level: number;
  not_allowed_as_primary: boolean | null;
  discouraged_as_primary: boolean | null;
  requires_more_specific_code: boolean | null;
  mortality_only: boolean | null;
  female_specific: boolean | null;
  male_specific: boolean | null;
};

export type IcdCatalogDetail = IcdCatalogNode & {
  parent_code: string | null;
  parent_name_vi: string;
  block_name_vi: string;
  chapter_number: string;
  chapter_name_vi: string;
  block_code_range: string;
  aliases_vi: string[];
  additional_coding_guidance_vi: string | null;
  additional_coding_guidance_en: string | null;
  coding_instructions: string[];
  neutral_guidance: string[];
};

export type IcdCatalogSearchResult = {
  items: IcdCatalogNode[];
  total: number;
};

export type NoteBanner = {
  state: "draft" | "approved";
  label: string;
  headline: string;
  detail: string;
  severity: "warning" | "info";
  requires_review: boolean;
  signed_at: string | null;
  signed_by_display_name: string | null;
};

export type NoteSignoffResponse = {
  note: NoteDetail;
  banner: NoteBanner;
  version_number: number;
  encounter_status: "open" | "closed" | "cancelled" | string;
};
