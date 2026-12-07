/* components/ui/primitives.tsx — nguyên tố hiển thị.
 * ============================================================================
 *
 * Mọi thành phần ở đây bám đúng token trong `app/globals.css`, nên muốn đổi hình
 * thức toàn hệ thống thì sửa CSS chứ không sửa chỗ này.
 */

import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";
import { initials } from "@/lib/format";

export function Avatar({ name, size = "" }: { name?: string | null; size?: "sm" | "lg" | "" }) {
  return (
    <span className={`avatar${size ? ` avatar--${size}` : ""}`} title={name || ""} aria-hidden="true">
      {initials(name)}
    </span>
  );
}

export function Chip({ label, tone = "" }: { label: ReactNode; tone?: string }) {
  return <span className={`chip${tone ? ` chip--${tone}` : ""}`}>{label}</span>;
}

/** Nhãn bắt buộc cho mọi luồng chưa có backend. */
export function DemoChip() {
  return <span className="chip chip--demo">Demo UI — API integration pending</span>;
}

export function Delta({ value, direction }: { value: string; direction?: "up" | "down" }) {
  const up = direction === "up";
  return (
    <span className={`delta delta--${up ? "up" : "down"}`}>
      <span>{up ? "↑" : "↓"}</span>
      <span>{value}</span>
    </span>
  );
}

export type BtnProps = {
  label?: ReactNode;
  variant?: "primary" | "danger" | "link" | "";
  size?: "sm" | "";
  icon?: IconName;
  iconClassName?: string;
  iconEnd?: IconName;
  type?: "button" | "submit";
  disabled?: boolean;
  title?: string;
  id?: string;
  className?: string;
  onClick?: () => void;
};

export function Btn({
  label,
  variant,
  size,
  icon,
  iconClassName,
  iconEnd,
  type = "button",
  disabled,
  title,
  id,
  className,
  onClick,
}: BtnProps) {
  const classes = ["btn"];
  if (variant) classes.push(`btn--${variant}`);
  if (size) classes.push(`btn--${size}`);
  if (className) classes.push(className);

  return (
    <button
      className={classes.join(" ")}
      type={type}
      disabled={disabled}
      title={title}
      id={id}
      // Không có `label` (nút chỉ-icon) thì `title` phải kiêm luôn tên cho trình
      // đọc màn hình — nếu không nút chỉ còn là một hình vẽ vô danh.
      aria-label={!label && title ? title : undefined}
      onClick={onClick}
    >
      {icon ? <Icon name={icon} size={size === "sm" ? 14 : 15} className={iconClassName} /> : null}
      {label ? <span>{label}</span> : null}
      {iconEnd ? <Icon name={iconEnd} size={15} /> : null}
    </button>
  );
}

export function IconBtn({
  name,
  label,
  plain,
  disabled,
  size = 16,
  onClick,
}: {
  name: IconName;
  label?: string;
  plain?: boolean;
  disabled?: boolean;
  size?: number;
  onClick?: () => void;
}) {
  return (
    <button
      className={`iconbtn${plain ? " iconbtn--plain" : ""}`}
      type="button"
      aria-label={label || String(name)}
      title={label || ""}
      disabled={disabled}
      onClick={onClick}
    >
      <Icon name={name} size={size} />
    </button>
  );
}

export function Tile({ name, variant = "" }: { name: IconName; variant?: string }) {
  return (
    <span className={`tile${variant ? ` tile--${variant}` : ""}`}>
      <Icon name={name} size={17} />
    </span>
  );
}

/**
 * Bọc mọi con số (kèm đơn vị nếu có) vào <span class="num"> để sinh hiệu, liều
 * lượng, thời gian nổi bật khi bác sĩ đọc lướt.
 *
 * Trả về mảng node React — KHÔNG dùng dangerouslySetInnerHTML, vì chuỗi đưa vào
 * đây là nội dung ghi chú do người dùng gõ.
 */
export function highlightNumbers(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern =
    /\d+(?:[.,]\d+)?(?:\/\d+(?:[.,]\d+)?)?\s*(?:%|độ\s?C|mmHg|lần\/phút|mg\/ngày|mg|ml|mcg|ngày|giờ|lần|tuổi)?/gi;

  let cursor = 0;
  let key = 0;
  let match: RegExpExecArray | null;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > cursor) {
      nodes.push(text.slice(cursor, match.index));
    }

    const token = match[0];
    cursor = match.index + token.length;

    // Chữ số dính ngay sau một chữ cái là một phần của từ, không phải số đo:
    // "SpO2", "B001", "COVID19"… Tô lên thì đọc thành "SpO" và "2" rời nhau.
    const before = text[match.index - 1];
    if (before && /\p{L}/u.test(before)) {
      nodes.push(token);
      continue;
    }

    // `\s*` có thể nuốt cả khoảng trắng cuối; trả lại để chữ không bị dính.
    const trimmed = token.trimEnd();
    nodes.push(
      <span className="num" key={`num-${key++}`}>
        {trimmed}
      </span>,
    );
    if (trimmed.length < token.length) {
      nodes.push(token.slice(trimmed.length));
    }
  }

  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}
