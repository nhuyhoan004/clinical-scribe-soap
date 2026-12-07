/* components/ui/states.tsx — trạng thái tải, rỗng, lỗi và dải cảnh báo. */

import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";
import { Btn } from "./primitives";

const SKELETON_WIDTHS = [100, 82, 91, 70, 88, 76];

export function Skeleton({ lines = 4 }: { lines?: number }) {
  return (
    <div style={{ padding: "20px" }}>
      {Array.from({ length: lines }, (_, index) => (
        <div key={index} className="skel" style={{ width: `${SKELETON_WIDTHS[index % 6]}%` }} />
      ))}
    </div>
  );
}

/** `dense` dùng khi trạng thái rỗng chỉ là một phần nhỏ của panel, không phải nội
 *  dung chính — khi đó nó nằm ngang cho đỡ chiếm chiều cao. */
export function EmptyState({
  title,
  text,
  action,
  compact,
  iconName,
  dense,
}: {
  title: string;
  text?: string;
  action?: ReactNode;
  compact?: boolean;
  iconName?: IconName;
  dense?: boolean;
}) {
  return (
    <div className={`state${compact ? " state--compact" : ""}${dense ? " state--dense" : ""}`}>
      <div className="state__icon">
        <Icon name={iconName || "inbox"} size={22} />
      </div>
      <div className="state__title">{title}</div>
      {text ? <div className="state__text">{text}</div> : null}
      {action || null}
    </div>
  );
}

export function ErrorState({
  message,
  status,
  onRetry,
}: {
  message: string;
  status?: number;
  onRetry?: () => void;
}) {
  return (
    <div className="state">
      <div className="state__icon state__icon--danger">
        <Icon name="alert" size={22} />
      </div>
      <div className="state__title">{status ? `Lỗi ${status}` : "Không gọi được API"}</div>
      <div className="state__text">{message}</div>
      {onRetry ? <Btn label="Thử lại" icon="refresh" onClick={onRetry} /> : null}
    </div>
  );
}

export function Banner({
  text,
  tone = "",
  title,
  iconName,
  spin,
}: {
  text: string;
  tone?: "danger" | "warn" | "info" | "";
  title?: string;
  iconName?: IconName;
  /** Icon quay tròn — cho banner báo một việc đang chạy ngầm (BL-016). */
  spin?: boolean;
}) {
  const fallback: IconName = tone === "danger" ? "alert" : tone === "info" ? "info" : "alert";
  return (
    <div className={`banner${tone ? ` banner--${tone}` : ""}`}>
      <Icon name={spin ? "spinner" : iconName || fallback} size={16} className={spin ? "animate-spin" : undefined} />
      <div>
        {title ? <b>{`${title} `}</b> : null}
        <span>{text}</span>
      </div>
    </div>
  );
}
