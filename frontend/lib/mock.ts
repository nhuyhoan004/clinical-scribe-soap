/* lib/mock.ts — phần dữ liệu KHÔNG đến từ backend.
 * ============================================================================
 *
 * File này đã thu gọn rất nhiều. Trước đây nó chứa cả bệnh án mẫu: lượt thoại,
 * bản nháp SOAP, mã ICD, lịch sử ghi chú đã ký, hàng chờ, thông báo. Sau khi
 * backend có `/encounters/{id}/transcripts`, `/encounters/{id}/soap-draft` và
 * `/chat`, những thứ đó đều lấy được thật — và giữ lại bản bịa là có hại: một
 * danh sách "ghi chú đã ký" hay một bảng mã ICD dựng sẵn nằm trong ca khám thật
 * là chỗ bác sĩ dễ tin nhầm nhất.
 *
 * Nguyên tắc còn lại: chỉ giữ ở đây thứ KHÔNG phải dữ liệu bệnh nhân.
 *
 *   • `PREFERENCES`  — công tắc tuỳ chọn, chưa có endpoint lưu, vẫn dán nhãn
 *                      "Demo UI — API integration pending" ở màn Cài đặt.
 *   • `SUGGESTIONS`  — câu gợi ý bấm nhanh cho ô chat. Đây là mẫu câu hỏi, KHÔNG
 *                      phải dữ liệu bệnh nhân; câu trả lời do agent thật sinh.
 *   • `DEMO_TRANSCRIPT` — hội thoại mẫu để bấm một nút là có ca khám thử được
 *                      luồng sinh SOAP. Nó đi qua đúng POST .../transcripts như
 *                      mọi bản ghi khác, nên sau khi lưu thì đó là dữ liệu thật
 *                      trong CSDL, không phải dữ liệu giả hiển thị trên màn hình.
 */

export type Preference = {
  key: string;
  label: string;
  desc: string;
  on: boolean;
};

export const PREFERENCES: Preference[] = [
  {
    key: "autodraft",
    label: "Tự sinh bản nháp khi đóng ca khám",
    desc: "Trợ lý dựng SOAP ngay khi có bản ghi hội thoại.",
    on: true,
  },
  {
    key: "lowconf",
    label: "Cảnh báo đoạn tin cậy thấp",
    desc: "Tô sáng đoạn máy nghe không chắc trong bản ghi.",
    on: true,
  },
  {
    key: "icdsuggest",
    label: "Gợi ý mã ICD-10",
    desc: "Đề xuất mã kèm điểm tin cậy và căn cứ trích dẫn.",
    on: true,
  },
  {
    key: "cosign",
    label: "Yêu cầu đồng ký",
    desc: "Ghi chú của bác sĩ nội trú cần bác sĩ điều trị đồng ký.",
    on: false,
  },
];

export const SUGGESTIONS: string[] = [
  "Tóm tắt ca khám trong 3 câu",
  "Lập dòng thời gian triệu chứng",
  "Hướng dẫn viết SOAP",
  "Kiểm tra note còn thiếu dữ kiện nào",
];

// Hội thoại đủ dữ kiện để workflow chạy hết: có chủ quan, sinh hiệu, khám thực
// thể, CHẨN ĐOÁN và kế hoạch. Thiếu chẩn đoán thì workflow dừng ở
// `needs_clarification` và không soạn SOAP — đúng thiết kế, nhưng khi đó không
// thử được đường đi đầy đủ.
export const DEMO_TRANSCRIPT: string = [
  "BS: Chào anh, hôm nay anh thấy trong người thế nào?",
  "BN: Tôi ho có đờm vàng 5 ngày rồi, sốt về chiều, tức ngực nhẹ.",
  "BS: Anh đo nhiệt độ được bao nhiêu?",
  "BN: 38 độ 5.",
  "BS: HA 130/85, M 92 lần/phút, nhịp thở 20 lần/phút, SpO2 96 phần trăm.",
  "BS: Nghe phổi có ran ẩm đáy phổi phải, không ran rít.",
  "BN: Tôi dị ứng penicillin, hồi nhỏ có bị hen nhưng nhiều năm nay không lên cơn.",
  "BS: Chẩn đoán là viêm phổi mắc phải cộng đồng thuỳ dưới phổi phải, mức độ nhẹ.",
  "BS: Kế hoạch: chụp X-quang ngực thẳng, công thức máu, CRP.",
  "BS: Dùng kháng sinh nhóm macrolid vì anh dị ứng penicillin, tránh nhóm beta-lactam.",
  "BS: Hạ sốt khi trên 38 độ 5, hẹn tái khám sau 3 ngày hoặc đến ngay nếu khó thở tăng.",
].join("\n");
