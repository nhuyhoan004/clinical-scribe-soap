/* components/Providers.tsx — cây provider dùng cho toàn ứng dụng.
 * ============================================================================
 *
 * Thứ tự có ý nghĩa:
 *   AuthProvider      — biết người dùng là ai (AppState cần `isAdmin`)
 *   AppStateProvider  — dữ liệu và các lệnh nạp
 *   OverlayHost       — TRONG CÙNG, để hộp thoại render ở đây thấy đủ hai lớp trên
 */

"use client";

import type { ReactNode } from "react";
import { AuthProvider } from "@/providers/AuthProvider";
import { AppStateProvider } from "@/providers/AppStateProvider";
import { OverlayHost } from "./OverlayHost";

export function Providers({ children }: { children: ReactNode }) {
  return (
    <AuthProvider>
      <AppStateProvider>
        {children}
        <OverlayHost />
      </AppStateProvider>
    </AuthProvider>
  );
}
