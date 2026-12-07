/* lib/highlight.tsx — làm nổi phần quan trọng trong chữ lâm sàng.
 * ============================================================================
 *
 * Ba nhóm được tô, chọn theo thứ đọc lướt dễ sai nhất trong bệnh án:
 *
 *   1. CON SỐ (`.num`)  — sinh hiệu, liều lượng, thời gian.
 *   2. PHỦ ĐỊNH (`.neg`) — "không sốt", "chưa nôn". Đọc sót chữ "không" là hiểu
 *      ngược hẳn; tô cả cụm "không + từ theo sau" chứ không chỉ chữ "không", vì
 *      một mình nó không nói lên điều gì.
 *   3. CHƯA CHẮC CHẮN (`.unc`) — "nhiều khả năng", "nghi ngờ". Đọc nhầm thành
 *      chẩn đoán xác định là biến phỏng đoán thành kết luận.
 *
 * Cùng bộ từ khoá với `src/extraction/semantic_vi.py` phía máy chủ (NEGATION_CUES,
 * UNCERTAINTY_CUES). Sửa một bên thì sửa cả hai.
 *
 * Không dùng dangerouslySetInnerHTML: chuỗi đưa vào đây là bệnh án do người dùng gõ.
 */

import type { ReactNode } from "react";

const WORD = "[\\p{L}\\p{N}_]";

/** Số kèm đơn vị. Giữ đúng biểu thức của bản trước để chữ không đổi cách tô. */
const NUMBER =
  "\\d+(?:[.,]\\d+)?(?:\\/\\d+(?:[.,]\\d+)?)?\\s*(?:%|độ\\s?C|độ|mmHg|bpm|lần\\/phút|mg\\/ngày|mg|ml|mcg|ngày|tháng|năm|giờ|phút|mét|lần|tuổi|kg|g|ký)?";

/** Dị ứng: đọc sót là hậu quả nặng nhất trong bệnh án — ưu tiên khớp trước phủ định. */
const ALLERGY = `(?:(?:không|chưa|tiền sử)\\s+(?:có\\s+)?)?dị ứng(?:\\s+${WORD}+){0,3}`;

/** Phủ định + từ ngay sau nó ("không sốt", "chưa nôn", "không có phản ứng thành bụng"). */
const NEGATION = `(?:không|chưa|phủ nhận|loại trừ|âm tính)(?:\\s+${WORD}+){0,3}`;

const UNCERTAINTY =
  "(?:nhiều khả năng|khả năng|nghi ngờ|nghi|có thể|theo dõi|chưa loại trừ|chưa xác nhận|chưa xác định|chẩn đoán phân biệt|hướng tới|có vẻ)";

/** Các đầu mục lâm sàng ("Lý do khám:", "Bệnh sử:", "Tiền sử:", "Dị ứng:", "Khám lâm sàng:", "Chẩn đoán:", "Điều trị:", v.v.) */
const SUBSECTION_HEAD =
  "(?:lý do khám|bệnh sử|tiền sử(?:\\s+bệnh(?:\\s+lý|\\s+bản thân|\\s+gia đình)?)?|thuốc(?:\\s+đang dùng)?|dị ứng(?:\\s+thuốc)?|tiền sử xã hội|sinh hiệu|dấu hiệu sinh tồn|khám lâm sàng|khám thực thể|kiểm tra thể chất|cận lâm sàng|kết quả|chẩn đoán(?:\\s+xác định|\\s+sơ bộ|\\s+phân biệt)?|đánh giá|điều trị|kế hoạch(?:\\s+điều trị)?|hướng xử trí|xét nghiệm bổ sung|theo dõi|dặn dò)\\s*:";

type Group = { className: string; source: string };

const GROUPS: Group[] = [
  { className: "head", source: SUBSECTION_HEAD },
  { className: "neg", source: ALLERGY },
  { className: "neg", source: NEGATION },
  { className: "unc", source: UNCERTAINTY },
  { className: "num", source: NUMBER },
];

/**
 * Ranh giới TỪ, nhận Unicode.
 *
 * Bản trước không có ranh giới nào, nên từ khoá khớp như chuỗi con: "xét nghiệm"
 * bị tô chữ "nghi" ở giữa và hiện ra thành "xét nghi ệm" — chữ bị cắt đôi, mà
 * "xét nghiệm" thì chẳng có gì là chưa chắc chắn.
 *
 * Không dùng `\b` được: `\b` của JavaScript chỉ coi [A-Za-z0-9_] là ký tự từ, nên
 * với "nghiệm" thì "ệ" bị tính là ranh giới và `\bnghi\b` VẪN khớp. Phải tự viết
 * lookaround với lớp ký tự Unicode.
 *
 * Đây đúng là ngữ nghĩa mà backend dùng: `(?<!\w){cue}(?!\w)` trong
 * `src/extraction/semantic_vi.py` — `\w` của Python nhận Unicode nên nó vốn đã
 * đúng; chỉ frontend lệch.
 */
const bounded = (source: string) => `(?<!${WORD})(?:${source})(?!${WORD})`;

// Một biểu thức duy nhất, các nhóm ghép theo thứ tự ưu tiên ở trên: cụm dài
// (phủ định, chưa chắc chắn) được khớp trước con số, để "không sốt 38 độ" không bị
// cắt vụn thành hai mẩu chồng nhau.
const PATTERN = new RegExp(
  GROUPS.map((group, index) => `(?<g${index}>${bounded(group.source)})`).join("|"),
  "giu",
);

/**
 * Trả về mảng node React. Cụm nào không thuộc nhóm nào thì giữ nguyên chữ.
 *
 * Chữ số dính ngay sau một chữ cái là một phần của từ, không phải số đo: "SpO2",
 * "B001", "COVID19" — tô lên thì đọc thành "SpO" và "2" rời nhau. Trước đây phải
 * kiểm chuyện đó bằng một nhánh `if` riêng ở vòng lặp; giờ ranh giới từ Unicode
 * trong `bounded()` đã chặn sẵn, nên nhánh đó bỏ đi chứ không để làm mã chết.
 */
export function highlightClinical(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let key = 0;

  for (const match of text.matchAll(PATTERN)) {
    const start = match.index ?? 0;
    const token = match[0];
    if (!token) continue;

    const groupIndex = GROUPS.findIndex((_, index) => match.groups?.[`g${index}`] !== undefined);
    const group = GROUPS[groupIndex];

    if (start > cursor) nodes.push(text.slice(cursor, start));

    const trimmed = token.trimEnd();
    nodes.push(
      <span className={group?.className ?? "num"} key={`h-${key++}`}>
        {trimmed}
      </span>,
    );
    if (trimmed.length < token.length) nodes.push(token.slice(trimmed.length));
    cursor = start + token.length;
  }

  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}
