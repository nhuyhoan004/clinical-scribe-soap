/* lib/richtext.tsx — hiện câu trả lời của trợ lý cho ra hình.
 * ============================================================================
 *
 * Agent trả về Markdown nhẹ: `**đậm**`, `*nghiêng*`, gạch đầu dòng `- `, và xuống
 * dòng. Trước đây bong bóng chat in nguyên chuỗi đó, nên bác sĩ đọc thấy
 * "**Đánh giá:** - Huyết áp: 130/85 mmHg. - Triệu chứng: ..." dồn thành một khối.
 *
 * Cố tình KHÔNG dùng thư viện markdown và KHÔNG dùng dangerouslySetInnerHTML: nội
 * dung này là câu trả lời của LLM về bệnh án, đưa qua đường HTML thô là mở cửa cho
 * cả XSS lẫn hiển thị ngoài ý muốn. Chỉ nhận đúng bốn thứ trên, còn lại là chữ.
 */

import type { ReactNode } from "react";

/** `**đậm**` và `*nghiêng*`. Quét một lượt, không đệ quy. */
function inline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /\*\*([^*]+)\*\*|\*([^*]+)\*/g;
  let cursor = 0;
  let key = 0;
  let match: RegExpExecArray | null;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > cursor) nodes.push(text.slice(cursor, match.index));
    if (match[1] !== undefined) {
      nodes.push(<strong key={`${keyPrefix}-b${key++}`}>{match[1]}</strong>);
    } else {
      nodes.push(<em key={`${keyPrefix}-i${key++}`}>{match[2]}</em>);
    }
    cursor = match.index + match[0].length;
  }

  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

/**
 * Tách thành dòng và gạch đầu dòng.
 *
 * Agent hay trả về gạch đầu dòng nằm ngay trong một dòng dài ("... - Huyết áp: ...
 * - Triệu chứng: ..."), nên tách thêm ở dấu " - " giữa câu chứ không chỉ ở đầu dòng.
 * Không tách dấu gạch nối dính chữ ("viêm dạ dày - tá tràng" thì có khoảng trắng hai
 * bên nhưng vế sau không bắt đầu bằng chữ hoa hay nhãn "X:") — nên yêu cầu vế sau
 * trông như một mục: bắt đầu bằng chữ hoa và có dấu hai chấm ở gần đầu.
 */
export function renderAssistantMessage(text: string): ReactNode {
  const source = String(text || "");
  const withBreaks = source.replace(/\s+-\s+(?=[A-ZĐÂÊÔƠƯÀ-Ỹ][^:\n]{0,40}:)/gu, "\n- ");

  const lines = withBreaks
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

  if (!lines.length) return null;

  return (
    <>
      {lines.map((line, index) => {
        const bullet = /^[-•*]\s+/.test(line);
        const body = bullet ? line.replace(/^[-•*]\s+/, "") : line;
        return (
          <div className={`bubble__line${bullet ? " bubble__item" : ""}`} key={index}>
            <span>{inline(body, `l${index}`)}</span>
          </div>
        );
      })}
    </>
  );
}
