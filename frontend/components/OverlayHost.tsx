/* components/OverlayHost.tsx — chỗ vẽ lớp phủ và thông báo popup (Toast) theo phong cách Sonner / Linear.
 * ============================================================================
 *
 * Thiết kế tối giản, tinh tế:
 * - Kính mờ (Frosted glass & Backdrop filter)
 * - Tự động xếp chồng (Stacked toasts) ở góc dưới phải
 * - Hiển thị spinner khi tải, icon tối giản cho Thành công / Lỗi / Cảnh báo / Thông tin
 * - Hỗ trợ nút hành động (Action button) và nút đóng nhẹ nhàng
 */

"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import {
  closeLayers,
  getOverlaySnapshot,
  getOverlayServerSnapshot,
  subscribeOverlay,
  toast,
} from "@/lib/overlay";

export function OverlayHost() {
  const { content, toasts } = useSyncExternalStore(
    subscribeOverlay,
    getOverlaySnapshot,
    getOverlayServerSnapshot,
  );
  const layersRef = useRef<HTMLDivElement>(null);

  // Escape đóng lớp phủ
  useEffect(() => {
    if (!content) return;
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeLayers();
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, [content]);

  // Đưa tiêu điểm vào lớp phủ
  useEffect(() => {
    if (!content) return;
    layersRef.current?.querySelector<HTMLElement>("input, textarea, select, button")?.focus();
  }, [content]);

  return (
    <>
      {/* Nơi gắn lớp phủ: ngăn kéo, hộp thoại, màn che. */}
      <div id="layers" ref={layersRef}>
        {content ? (
          <>
            <div className="scrim" onClick={closeLayers} />
            {content}
          </>
        ) : null}
      </div>

      {/* Danh sách thông báo popup cao cấp (Sonner-style Toasts) */}
      <div className="toaster" aria-live="polite" role="region" aria-label="Thông báo hệ thống">
        {toasts.map((item) => {
          const isSpinner = item.tone === "loading";
          const iconName: IconName =
            item.tone === "ok"
              ? "check"
              : item.tone === "danger"
                ? "alert"
                : item.tone === "warn"
                  ? "alert"
                  : item.tone === "loading"
                    ? "spinner"
                    : "info";

          return (
            <div
              key={item.id}
              role="status"
              className={`sonner-toast sonner-toast--${item.tone}`}
            >
              <div className={`sonner-toast__icon sonner-toast__icon--${item.tone}`}>
                <span className={isSpinner ? "sonner-toast__spinner" : ""}>
                  <Icon name={iconName} size={15} />
                </span>
              </div>

              <div className="sonner-toast__content">
                {item.title ? (
                  <div className="sonner-toast__title">{item.title}</div>
                ) : null}
                <div className="sonner-toast__message">{item.text}</div>
                {item.description ? (
                  <div className="sonner-toast__desc">{item.description}</div>
                ) : null}
              </div>

              {item.action ? (
                <button
                  type="button"
                  className="sonner-toast__action"
                  onClick={() => {
                    item.action?.onClick();
                    toast.dismiss(item.id);
                  }}
                >
                  {item.action.label}
                </button>
              ) : null}

              <button
                type="button"
                className="sonner-toast__close"
                aria-label="Đóng"
                onClick={() => toast.dismiss(item.id)}
              >
                <Icon name="x" size={13} />
              </button>

              {item.duration > 0 ? (
                <div
                  className={`sonner-toast__bar sonner-toast__bar--${item.tone}`}
                  style={{ animationDuration: `${item.duration}ms` }}
                />
              ) : null}
            </div>
          );
        })}
      </div>
    </>
  );
}
