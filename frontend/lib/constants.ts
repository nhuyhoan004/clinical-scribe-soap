/* lib/constants.ts — hằng số hiển thị dùng chung giữa các màn hình. */

import type { SoapSubsection } from "@/lib/types";

export const ROLE_LABELS: Record<string, string> = { clinician: "Bác sĩ", admin: "Quản trị viên" };

export const GENDER_LABELS: Record<string, string> = {
  male: "Nam",
  female: "Nữ",
  other: "Khác",
  unknown: "Chưa rõ",
};

export type StatusMeta = { label: string; tone: string };

export const ENCOUNTER_STATUS: Record<string, StatusMeta> = {
  open: { label: "Đang mở", tone: "ok" },
  closed: { label: "Đã đóng", tone: "" },
  cancelled: { label: "Đã huỷ", tone: "danger" },
};

export const TRANSCRIPT_STATUS: Record<string, StatusMeta> = {
  pending: { label: "Chờ xử lý", tone: "warn" },
  processing: { label: "Đang xử lý", tone: "info" },
  completed: { label: "Hoàn tất", tone: "ok" },
  failed: { label: "Thất bại", tone: "danger" },
};

export const WORKFLOW_STATUS: Record<string, StatusMeta> = {
  pending_review: { label: "Chờ bác sĩ rà soát", tone: "ok" },
  ready_for_review: { label: "Chờ bác sĩ rà soát", tone: "ok" },
  needs_clarification: { label: "Cần bổ sung dữ kiện", tone: "warn" },
  extraction_failed: { label: "Trích xuất thất bại", tone: "danger" },
  // Bốn trạng thái dừng còn lại của workflow (src/workflow/graph.py). Thiếu chúng
  // thì chip hiện nguyên chuỗi máy như "unsupported_language" — bác sĩ đọc không ra.
  unsupported_language: { label: "Không nhận được ngôn ngữ", tone: "danger" },
  soap_failed: { label: "Soạn SOAP thất bại", tone: "danger" },
  processing: { label: "Đang xử lý", tone: "info" },
  failed: { label: "Thất bại", tone: "danger" },
};

// Giá trị phải khớp CHÍNH XÁC chuỗi backend trả về (có tiền tố `auth.`), nếu
// không bộ lọc sẽ luôn ra rỗng.
export const AUDIT_ACTIONS = [
  { value: "", label: "Tất cả hành động" },
  { value: "auth.login_succeeded", label: "Đăng nhập thành công" },
  { value: "auth.login_failed", label: "Đăng nhập thất bại" },
  { value: "auth.login_locked", label: "Khoá tài khoản" },
  { value: "auth.refresh_reuse_detected", label: "Phát hiện tái dùng token" },
];

export const SOAP_LETTERS: Record<SoapKey, string> = {
  S: "Chủ quan (Subjective)",
  O: "Khách quan (Objective)",
  A: "Đánh giá (Assessment)",
  P: "Kế hoạch (Plan)",
};

export type SoapKey = "S" | "O" | "A" | "P";

/** Khớp `key` của `SoapSectionDetail` (server) — dùng để tra khối rỗng có phải "Chưa ghi nhận" hay không. */
export const SOAP_BACKEND_KEYS: Record<SoapKey, "subjective" | "objective" | "assessment" | "plan"> = {
  S: "subjective",
  O: "objective",
  A: "assessment",
  P: "plan",
};

export const SOAP_SUBSECTION_TITLES: Record<SoapSubsection, string> = {
  chief_complaint: "LÝ DO KHÁM",
  history_of_present_illness: "BỆNH SỬ",
  past_medical_history: "TIỀN SỬ",
  medications: "THUỐC ĐANG DÙNG",
  allergies: "DỊ ỨNG",
  social_history: "TIỀN SỬ XÃ HỘI",
  review_of_systems: "ĐÁNH GIÁ CÁC HỆ THỐNG",
  vital_signs: "DẤU HIỆU SINH TỒN",
  physical_exam: "KIỂM TRA THỂ CHẤT",
  results: "KẾT QUẢ",
  clinical_assessment: "ĐÁNH GIÁ",
  treatment: "ĐIỀU TRỊ",
  additional_testing: "XÉT NGHIỆM BỔ SUNG",
  follow_up: "THEO DÕI",
  general: "THÔNG TIN KHÁC",
};

const SOAP_SUBSECTION_TITLE_SET = new Set<string>(Object.values(SOAP_SUBSECTION_TITLES));

const COMMON_SUBSECTION_PATTERNS = [
  /^lý do khám(?:\s+chữa bệnh)?(?:\s*:)?$/i,
  /^bệnh sử(?:\s*:)?$/i,
  /^tiền sử(?:\s+bệnh(?:\s+lý|\s+bản thân|\s+gia đình)?)?(?:\s*:)?$/i,
  /^thuốc(?:\s+đang dùng|\s+sử dụng)?(?:\s*:)?$/i,
  /^dị ứng(?:\s+thuốc)?(?:\s*:)?$/i,
  /^tiền sử xã hội(?:\s*:)?$/i,
  /^đánh giá(?:\s+các)?\s+hệ thống(?:\s*:)?$/i,
  /^(?:dấu hiệu sinh tồn|sinh hiệu)(?:\s*:)?$/i,
  /^(?:kiểm tra thể chất|khám lâm sàng|khám thực thể|thực thể)(?:\s*:)?$/i,
  /^(?:kết quả|cận lâm sàng|kết quả xét nghiệm)(?:\s*:)?$/i,
  /^(?:đánh giá|chẩn đoán(?:\s+xác định|\s+sơ bộ|\s+phân biệt)?)(?:\s*:)?$/i,
  /^(?:điều trị|kế hoạch điều trị|kế hoạch|y lệnh|hướng xử trí)(?:\s*:)?$/i,
  /^(?:xét nghiệm bổ sung|đề nghị cận lâm sàng)(?:\s*:)?$/i,
  /^(?:theo dõi|dặn dò|hẹn tái khám)(?:\s*:)?$/i,
  /^thông tin khác(?:\s*:)?$/i,
];

export function isSoapSubsectionTitle(value: string): boolean {
  const clean = value.trim();
  if (SOAP_SUBSECTION_TITLE_SET.has(clean)) return true;
  return COMMON_SUBSECTION_PATTERNS.some((pattern) => pattern.test(clean));
}

export const PAGE_SIZE = 8;

/** Các tab của bàn làm việc, theo đúng thứ tự bác sĩ soát từ đầu tới cuối. */
export const WORK_TABS = [
  { key: "summary", label: "Tóm tắt" },
  { key: "transcript", label: "Bản ghi" },
  { key: "note", label: "Soạn ghi chú" },
  { key: "icd", label: "Mã ICD" },
  { key: "versions", label: "Phiên bản" },
] as const;

export type WorkTabKey = (typeof WORK_TABS)[number]["key"];

/* ---- Điều hướng ----------------------------------------------------------- */

/**
 * Điều hướng chỉ gồm màn hình có endpoint thật đứng sau.
 *
 * Đã bỏ ba mục trước đây:
 *   • "Soát bản ghi" và "Duyệt mã ICD" — backend chỉ có transcript và ICD THEO
 *     TỪNG ca khám (`/encounters/{id}/transcripts`,
 *     `/encounters/{id}/soap-draft`). Một trang đứng riêng không có ngữ cảnh ca
 *     khám thì chỉ hiện được dữ liệu bịa, mà chức năng thật của chúng đã nằm sẵn
 *     ở tab "Bản ghi" và "Mã ICD" trong bàn làm việc.
 *   • "Lịch sử ghi chú" — không route nào liệt kê note. Khác hàng chờ (suy ra
 *     được từ /encounters), cái này không suy ra được từ gì cả. Một danh sách
 *     "ghi chú đã ký" bịa ra là màn hình dễ gây hại nhất: bác sĩ có thể tin là
 *     đã ký thật.
 */
export const PAGE_TITLES: Record<string, string> = {
  overview: "Tổng quan",
  encounters: "Ca khám",
  workspace: "Bàn làm việc",
  queue: "Việc cần làm",
  icd: "Từ điển ICD",
  analytics: "Phân tích vận hành",
  audit: "Nhật ký kiểm toán",
  users: "Quản lý tài khoản",
  settings: "Hồ sơ & cài đặt",
};

/** Đường dẫn của từng màn hình. Bàn làm việc nằm dưới /encounters/{id}. */
export const PAGE_PATHS: Record<string, string> = {
  overview: "/",
  encounters: "/encounters",
  queue: "/queue",
  icd: "/icd",
  analytics: "/admin/analytics",
  audit: "/admin/audit",
  users: "/admin/users",
  settings: "/settings",
};
