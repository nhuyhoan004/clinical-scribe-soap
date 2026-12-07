/* lib/overlay.ts — trạng thái lớp phủ và hệ thống Toast / Modal theo chuẩn Sonner / Linear.
 * ============================================================================
 *
 * Quản lý trạng thái hộp thoại, ngăn kéo và hệ thống thông báo đa cấp độ
 * (Success, Error, Warning, Info, Loading, Promise) với thiết kế tối giản,
 * hiệu ứng kính mờ (glassmorphism), hoạt ảnh trôi mượt mà và tự hủy thông minh.
 */

import type { ReactNode } from "react";

export type ToastTone = "info" | "ok" | "danger" | "warn" | "loading";

export type ToastAction = {
  label: string;
  onClick: () => void;
};

export type ToastOptions = {
  title?: string;
  description?: string;
  tone?: ToastTone;
  duration?: number;
  action?: ToastAction;
};

export type ToastItem = {
  id: number;
  text: string;
  title?: string;
  description?: string;
  tone: ToastTone;
  action?: ToastAction;
  duration: number;
  createdAt: number;
};

export type OverlaySnapshot = {
  content: ReactNode;
  toasts: ToastItem[];
};

let snapshot: OverlaySnapshot = { content: null, toasts: [] };
const listeners = new Set<() => void>();
let nextToastId = 0;

function emit(next: OverlaySnapshot) {
  snapshot = next;
  for (const listener of listeners) listener();
}

export function subscribeOverlay(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getOverlaySnapshot(): OverlaySnapshot {
  return snapshot;
}

const SERVER_SNAPSHOT: OverlaySnapshot = { content: null, toasts: [] };

export function getOverlayServerSnapshot(): OverlaySnapshot {
  return SERVER_SNAPSHOT;
}

export function openOverlay(node: ReactNode) {
  emit({ ...snapshot, content: node });
}

export function closeLayers() {
  if (snapshot.content === null) return;
  emit({ ...snapshot, content: null });
}

export function dismissToast(id: number) {
  emit({ ...snapshot, toasts: snapshot.toasts.filter((item) => item.id !== id) });
}

function createToast(
  message: string,
  options?: ToastOptions | string,
  maybeDuration?: number,
): number {
  let opts: ToastOptions = {};
  if (typeof options === "string") {
    opts = { title: options, duration: maybeDuration };
  } else if (options) {
    opts = options;
  }

  // Tự động gán tone theo ngữ cảnh nếu không truyền rõ
  let defaultTone: ToastTone = "info";
  const lower = (message + " " + (opts.title || "")).toLowerCase();
  if (
    lower.includes("lỗi") ||
    lower.includes("thất bại") ||
    lower.includes("không thể") ||
    lower.includes("sai") ||
    lower.includes("error")
  ) {
    defaultTone = "danger";
  } else if (
    lower.includes("thành công") ||
    lower.includes("đã xoá") ||
    lower.includes("đã ký") ||
    lower.includes("đã lưu") ||
    lower.includes("đã tạo") ||
    lower.includes("đã sao chép") ||
    lower.includes("success")
  ) {
    defaultTone = "ok";
  } else if (
    lower.includes("cảnh báo") ||
    lower.includes("chú ý") ||
    lower.includes("chưa") ||
    lower.includes("warning")
  ) {
    defaultTone = "warn";
  }

  const tone = opts.tone || defaultTone;
  const id = (nextToastId += 1);
  const duration =
    opts.duration ?? (tone === "danger" ? 5200 : tone === "loading" ? 0 : 3600);

  const item: ToastItem = {
    id,
    text: message,
    title: opts.title,
    description: opts.description,
    tone,
    action: opts.action,
    duration,
    createdAt: Date.now(),
  };

  // Giữ tối đa 4 toast mới nhất trên màn hình
  const currentToasts = snapshot.toasts.slice(-3);
  emit({ ...snapshot, toasts: [...currentToasts, item] });

  if (duration > 0) {
    setTimeout(() => {
      dismissToast(id);
    }, duration);
  }

  return id;
}

export const toast = Object.assign(createToast, {
  success: (message: string, options?: ToastOptions | string) =>
    createToast(
      message,
      typeof options === "string" ? { tone: "ok", title: options } : { tone: "ok", ...options },
    ),
  error: (message: string, options?: ToastOptions | string) =>
    createToast(
      message,
      typeof options === "string"
        ? { tone: "danger", title: options, duration: 5500 }
        : { tone: "danger", duration: 5500, ...options },
    ),
  warn: (message: string, options?: ToastOptions | string) =>
    createToast(
      message,
      typeof options === "string" ? { tone: "warn", title: options } : { tone: "warn", ...options },
    ),
  info: (message: string, options?: ToastOptions | string) =>
    createToast(
      message,
      typeof options === "string" ? { tone: "info", title: options } : { tone: "info", ...options },
    ),
  loading: (message: string, options?: ToastOptions | string) =>
    createToast(
      message,
      typeof options === "string"
        ? { tone: "loading", title: options, duration: 0 }
        : { tone: "loading", duration: 0, ...options },
    ),
  promise: async <T>(
    promise: Promise<T>,
    messages: {
      loading: string;
      success: string | ((data: T) => string);
      error: string | ((err: unknown) => string);
    },
  ): Promise<T> => {
    const toastId = createToast(messages.loading, { tone: "loading", duration: 0 });
    try {
      const data = await promise;
      dismissToast(toastId);
      const successMsg =
        typeof messages.success === "function" ? messages.success(data) : messages.success;
      createToast(successMsg, { tone: "ok" });
      return data;
    } catch (err) {
      dismissToast(toastId);
      const errorMsg =
        typeof messages.error === "function" ? messages.error(err) : messages.error;
      createToast(errorMsg, { tone: "danger" });
      throw err;
    }
  },
  dismiss: dismissToast,
});
