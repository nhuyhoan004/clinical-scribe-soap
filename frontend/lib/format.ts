/* lib/format.ts — định dạng chuỗi dùng chung.
 * ============================================================================
 *
 * Port nguyên hành vi các hàm định dạng của `ui.js`. Giữ đúng locale "vi-VN" và
 * đúng chuỗi thay thế "—" khi không có giá trị, để bảng không đổi hình thức.
 */

/** Chữ viết tắt cho ảnh đại diện: tối đa 2 ký tự đầu của hai từ ngoài cùng. */
export function initials(name?: string | null): string {
  const words = String(name || "?")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!words.length) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[words.length - 1][0]).toUpperCase();
}

/** UUID rút gọn để hiện trên breadcrumb và bảng mà không tràn cột. */
export function shortId(value?: string | null): string {
  const text = String(value || "");
  return text.length > 12 ? `${text.slice(0, 8)}…` : text;
}

export function formatDateTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatDate(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function formatTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
}

/** Dung lượng tệp cho người đọc: 812 B / 12,4 KB / 3,1 MB. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kilobytes = bytes / 1024;
  if (kilobytes < 1024) return `${kilobytes.toFixed(1).replace(".", ",")} KB`;
  return `${(kilobytes / 1024).toFixed(1).replace(".", ",")} MB`;
}
