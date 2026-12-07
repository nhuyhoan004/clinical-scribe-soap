/* lib/upload.ts — luật kiểm tệp bản ghi phía client, dùng chung.
 * ============================================================================
 *
 * Máy chủ mới là nơi quyết định (`src/services/transcript_uploads.py`); chỗ này chỉ
 * để báo lỗi ngay khi bác sĩ vừa chọn tệp, khỏi phải chờ một vòng mạng. Hai bên cố
 * ý dùng cùng con số và cùng câu chữ để không hiện hai thông điệp khác nhau cho
 * cùng một lỗi.
 *
 * Tách khỏi component vì cả ô "Thêm bản ghi" lẫn hộp thoại "Ca khám mới" đều cần,
 * và hai bản sao sẽ trôi khỏi nhau.
 */

/** Khớp `SUPPORTED_EXTENSIONS` phía máy chủ. */
export const ACCEPT = ".txt,.md,.docx";
export const ALLOWED_EXTENSIONS = [".txt", ".md", ".docx"];
/** Khớp `MAX_UPLOAD_BYTES` phía máy chủ. */
export const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;

export const KIND_LABELS: Record<string, string> = {
  txt: "Văn bản thuần (.txt)",
  md: "Markdown (.md)",
  docx: "Word (.docx)",
};

export function extensionOf(name: string): string {
  const index = name.lastIndexOf(".");
  return index === -1 ? "" : name.slice(index).toLowerCase();
}

export function kindLabel(name: string): string {
  return KIND_LABELS[extensionOf(name).slice(1)] ?? "—";
}

/** Câu lỗi để hiện thẳng cho bác sĩ, hoặc null nếu tệp dùng được. */
export function validateFile(file: File): string | null {
  const extension = extensionOf(file.name);
  if (!ALLOWED_EXTENSIONS.includes(extension)) {
    return `Chỉ nhận tệp ${ALLOWED_EXTENSIONS.join(", ")}. Tệp vừa chọn có phần mở rộng “${extension || "không rõ"}”.`;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `Tệp ${(file.size / 1024 / 1024).toFixed(1).replace(".", ",")} MB vượt giới hạn 5 MB.`;
  }
  if (file.size === 0) return "Tệp rỗng.";
  return null;
}

/* ---- Ghi âm buổi khám (BL-013) --------------------------------------------
 *
 * Đường riêng, KHÔNG dùng chung hằng số ở trên: backend cũng tách bảng
 * `recordings` khỏi `TranscriptUpload` (xem `src/services/recordings.py`), và
 * giới hạn dung lượng khác hẳn (ghi âm nặng hơn văn bản rất nhiều).
 */

/** Khớp `AUDIO_EXTENSIONS` phía máy chủ (`src/services/recordings.py`). */
export const AUDIO_ACCEPT = ".mp3,.wav,.m4a,.webm,.mp4,.ogg";
export const AUDIO_ALLOWED_EXTENSIONS = [".mp3", ".wav", ".m4a", ".webm", ".mp4", ".ogg"];
/** Khớp `MAX_RECORDING_UPLOAD_BYTES` phía máy chủ. */
export const MAX_RECORDING_UPLOAD_BYTES = 100 * 1024 * 1024;

export function audioKindLabel(name: string): string {
  const extension = extensionOf(name).slice(1);
  return extension ? extension.toUpperCase() : "—";
}

/** Câu lỗi để hiện thẳng cho bác sĩ, hoặc null nếu tệp ghi âm dùng được. */
export function validateAudioFile(file: File): string | null {
  const extension = extensionOf(file.name);
  if (!AUDIO_ALLOWED_EXTENSIONS.includes(extension)) {
    return `Chỉ nhận tệp ghi âm ${AUDIO_ALLOWED_EXTENSIONS.join(", ")}. Tệp vừa chọn có phần mở rộng “${extension || "không rõ"}”.`;
  }
  if (file.size > MAX_RECORDING_UPLOAD_BYTES) {
    return `Tệp ${(file.size / 1024 / 1024).toFixed(1).replace(".", ",")} MB vượt giới hạn 100 MB.`;
  }
  if (file.size === 0) return "Tệp rỗng.";
  return null;
}

/** Thông điệp cuối của worker STT, dùng chung ở cả luồng tạo ca và tab Bản ghi. */
const STT_ERROR_MESSAGES: Record<string, string> = {
  provider_auth_failed: "Khóa Gemini không hợp lệ hoặc đã bị thu hồi. Kiểm tra GEMINI_API_KEY rồi tải lại audio.",
  provider_ip_restricted: "Khóa Gemini hợp lệ nhưng IP của máy chủ chưa nằm trong allowlist. Cập nhật Application restrictions của key rồi tải lại audio.",
  provider_model_not_found: "Model Gemini phiên âm không tồn tại hoặc tài khoản chưa được cấp quyền.",
  provider_rate_limited: "Gemini đang giới hạn lưu lượng. Vui lòng tải lại audio sau.",
  provider_invalid_request: "Gemini từ chối định dạng yêu cầu phiên âm. Kiểm tra cấu hình model.",
  provider_timeout: "Gemini không phản hồi trong thời gian cho phép.",
  missing_word_annotations: "Gemini không trả về timestamp theo từng từ cho audio này.",
  diarization_failed: "Không tách được người nói từ bản ghi âm.",
  missing_speaker_annotations: "Gemini không trả về nhãn người nói cho bản ghi âm.",
};

export function sttFailureMessage(code: string | null): string {
  const normalized = code || "stt_failed";
  return STT_ERROR_MESSAGES[normalized] || `Phiên âm thất bại (${normalized}). Vui lòng kiểm tra cấu hình STT.`;
}
