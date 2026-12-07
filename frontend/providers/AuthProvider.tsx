/* providers/AuthProvider.tsx — phiên đăng nhập.
 * ============================================================================
 *
 * Port của phần "Phiên đăng nhập" trong `app.js`: boot -> có token thì gọi
 * /auth/me để mở vỏ ứng dụng, không thì về màn hình đăng nhập.
 *
 * `status === "booting"` là lúc chưa biết người dùng đã đăng nhập chưa. Trong
 * trạng thái đó KHÔNG vẽ gì cả — đúng như bản tĩnh để cả `#login` và `#app` ở
 * trạng thái `hidden` cho tới khi `boot()` chạy xong. Nhờ vậy máy chủ cũng không
 * dựng sẵn màn hình nào, nên không có màn "nháy" sai và không có mã nào đọc
 * `localStorage`/`location` lúc chưa có trình duyệt.
 */

"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import * as api from "@/lib/api";
import { apiConfig } from "@/lib/config";
import type { Tokens, User } from "@/lib/types";

export type AuthStatus = "booting" | "anon" | "ready";

/** Dải thông báo hiện trên màn hình đăng nhập. */
export type LoginNotice = { text: string; kind: "danger" | "warn" | "info" };

type AuthContextValue = {
  status: AuthStatus;
  user: User | null;
  notice: LoginNotice | null;
  isAdmin: boolean;
  setNotice: (notice: LoginNotice | null) => void;
  /** Đăng nhập bằng email/mật khẩu. Trả về câu lỗi, hoặc null nếu vào được. */
  signIn: (email: string, password: string) => Promise<string | null>;
  /** Về màn hình đăng nhập. Không gọi API — dùng cho đăng xuất và mất phiên. */
  goAnon: (notice?: LoginNotice | null) => void;
  /** Ghi đè bản ghi người dùng đang giữ, sau khi máy chủ xác nhận một thay đổi. */
  applyUser: (next: User) => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth phải nằm trong AuthProvider");
  return value;
}

/**
 * Người dùng đã đăng nhập. Dùng trong các màn hình nằm sau cổng đăng nhập, nơi
 * `user` chắc chắn có — tránh phải kiểm tra null ở từng chỗ đọc `display_name`.
 */
export function useUser(): User {
  const { user } = useAuth();
  if (!user) throw new Error("useUser chỉ dùng được sau khi đã đăng nhập");
  return user;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("booting");
  const [user, setUser] = useState<User | null>(null);
  const [notice, setNotice] = useState<LoginNotice | null>(null);

  const goAnon = useCallback((next?: LoginNotice | null) => {
    setUser(null);
    setStatus("anon");
    // Không truyền thông báo riêng thì hiện cảnh báo cấu hình API (nếu có) —
    // im lặng dùng mặc định là cách chắc chắn nhất để người review tưởng backend
    // hỏng trong khi thật ra link bị gõ sai.
    const warning = apiConfig().warning;
    setNotice(next !== undefined ? next : warning ? { text: warning, kind: "danger" } : null);
  }, []);

  /** Nạp /auth/me rồi mở vỏ ứng dụng. */
  const enterApp = useCallback(async (): Promise<boolean> => {
    const response = await api.me();
    if (!response.ok) {
      api.store.clear();
      goAnon();
      return false;
    }
    setUser(await response.json());
    setNotice(null);
    setStatus("ready");
    return true;
  }, [goAnon]);

  const signIn = useCallback(
    async (email: string, password: string): Promise<string | null> => {
      try {
        const { response, body } = await api.login(email, password);
        if (!response.ok) {
          return typeof body.detail === "string" ? body.detail : `Đăng nhập thất bại (HTTP ${response.status})`;
        }
        api.store.save(body as unknown as Tokens);
        await enterApp();
        return null;
      } catch (error) {
        return `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`;
      }
    },
    [enterApp],
  );

  // Khởi động. Chạy đúng một lần sau khi mount ở trình duyệt.
  useEffect(() => {
    let cancelled = false;

    (async () => {
      if (!api.store.access) {
        if (!cancelled) goAnon();
        return;
      }
      try {
        await enterApp();
      } catch (error) {
        if (!cancelled) {
          goAnon({
            text: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`,
            kind: "danger",
          });
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [enterApp, goAnon]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      notice,
      isAdmin: user?.role === "admin",
      setNotice,
      signIn,
      goAnon,
      applyUser: setUser,
    }),
    [status, user, notice, signIn, goAnon],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
