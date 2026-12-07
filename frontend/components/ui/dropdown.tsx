/* components/ui/dropdown.tsx — menu thả xuống cho các thao tác phụ.
 * ============================================================================
 *
 * Dùng cho các hành động ít dùng hoặc mang tính huỷ diệt (như xoá ca khám),
 * giúp thanh công cụ chính luôn thoáng gọn, tránh bấm nhầm và giữ phân cấp thị giác.
 */

"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

export type MenuItem = {
  key: string;
  label: ReactNode;
  sub?: string;
  icon?: IconName;
  tone?: "danger" | "default";
  dividerBefore?: boolean;
  disabled?: boolean;
  onClick: () => void;
};

export function ActionMenu({
  items,
  triggerLabel,
  triggerIcon = "dots",
  title = "Thao tác khác",
  align = "right",
}: {
  items: (MenuItem | null | false | undefined)[];
  triggerLabel?: ReactNode;
  triggerIcon?: IconName;
  title?: string;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  const visibleItems = items.filter((item): item is MenuItem => Boolean(item));

  useEffect(() => {
    if (!open) return;

    function onPointerDown(e: MouseEvent | TouchEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
      }
    }

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    document.addEventListener("keydown", onKeyDown);

    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if (!visibleItems.length) return null;

  return (
    <div className="dropdown" ref={containerRef}>
      <button
        type="button"
        className={`dropdown__trigger${open ? " is-open" : ""}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={title}
        title={title}
        onClick={() => setOpen((prev) => !prev)}
      >
        <Icon name={triggerIcon} size={15} />
        {triggerLabel ? <span>{triggerLabel}</span> : null}
      </button>

      {open ? (
        <div className={`dropdown__menu dropdown__menu--${align}`} role="menu">
          {visibleItems.map((item, index) => {
            const isDanger = item.tone === "danger";
            return (
              <div key={item.key}>
                {item.dividerBefore || (isDanger && index > 0) ? (
                  <div className="dropdown__divider" />
                ) : null}
                <button
                  type="button"
                  role="menuitem"
                  disabled={item.disabled}
                  className={`dropdown__item${isDanger ? " dropdown__item--danger" : ""}`}
                  onClick={() => {
                    setOpen(false);
                    item.onClick();
                  }}
                >
                  {item.icon ? (
                    <span className="dropdown__item-icon">
                      <Icon name={item.icon} size={14} />
                    </span>
                  ) : null}
                  <div className="dropdown__item-text">
                    <span className="dropdown__item-label">{item.label}</span>
                    {item.sub ? <span className="dropdown__item-sub">{item.sub}</span> : null}
                  </div>
                </button>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
