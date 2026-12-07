/* lib/review.ts — câu chữ cho dấu "cần rà soát" trên từng câu SOAP.
 * ============================================================================
 *
 * Bản sao có chủ đích của `_REVIEW_REASON_TEXT` phía backend
 * (`src/services/note_generation.py`). Giữ ở frontend vì đây là câu hiển thị,
 * không phải quyết định lâm sàng: backend vẫn là nơi duy nhất quyết định dữ kiện
 * nào mang cờ `warning_review`.
 *
 * Chỉ dùng khi note được sinh dưới profile `minimal`. Ở `strict`, dữ kiện cần rà
 * soát đã bị giữ ngoài bản nháp nên không có gì để đánh dấu.
 */

const REVIEW_REASON_TEXT: Record<string, string> = {
  assertion_conflict: "Trợ lý chưa chắc câu này đang khẳng định hay phủ định",
  temporality_conflict: "Trợ lý chưa chắc thông tin này thuộc hiện tại, quá khứ hay kế hoạch",
  provenance_conflict: "Trợ lý chưa chắc thông tin này do bệnh nhân kể hay bác sĩ xác nhận",
  modifier_not_grounded: "Một chi tiết về phủ định, thời gian hoặc mức độ chưa khớp rõ với bản ghi",
  safety_qualifier_missing: "Thông tin thuốc còn thiếu chi tiết an toàn (liều, đường dùng)",
  claim_quote_not_grounded: "Câu khẳng định chưa khớp chính xác với lời trong bản ghi",
  claim_quote_incomplete: "Câu trích dẫn làm căn cứ có thể chưa đầy đủ",
  antecedent_not_grounded: "Câu này phụ thuộc một lượt thoại trước mà trợ lý chưa neo chắc",
  antecedent_ambiguous: "Câu này có thể đang trả lời cho nhiều lượt hỏi khác nhau",
  antecedent_modifier_conflict: "Chi tiết ở lượt trước và lượt này chưa thống nhất",
};

const FALLBACK = "Trợ lý chưa đủ chắc chắn về chi tiết của câu này";

/** Câu giải thích cho dấu cảnh báo. Ghép mọi lý do đã biết, không chỉ lý do đầu. */
export function reviewReasonText(issueTypes: string[]): string {
  const reasons = issueTypes.map((type) => REVIEW_REASON_TEXT[type]).filter(Boolean);
  if (!reasons.length) return FALLBACK;
  return Array.from(new Set(reasons)).join(". ");
}

/** Nhãn tiếng Việt của trường checklist, để không hiện tên trường kỹ thuật. */
export const MISSING_FIELD_LABEL: Record<string, string> = {
  assessment: "chẩn đoán",
  plan: "chỉ định",
  chief_complaint: "lý do khám",
  allergy: "tiền sử dị ứng",
  medication: "thuốc đang dùng",
};
