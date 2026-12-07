/* app/(shell)/admin/layout.tsx — cổng chung cho mọi trang quản trị.
 * ============================================================================
 *
 * Chặn ở ĐÂY một lần, không lặp lại `if (!isAdmin)` trong từng trang con.
 * Vẫn chỉ là kiểm tra phía client (token nằm trong localStorage, xem
 * `(shell)/layout.tsx`) — API backend mới là chốt chặn thật.
 */

"use client";

import type { ReactNode } from "react";
import { Card, PageHead } from "@/components/ui/layout";
import { EmptyState } from "@/components/ui/states";
import { useAuth } from "@/providers/AuthProvider";

export default function AdminLayout({ children }: { children: ReactNode }) {
  const { isAdmin } = useAuth();

  if (!isAdmin) {
    return (
      <>
        <PageHead title="Quản trị" />
        <Card
          body={
            <EmptyState
              title="Bạn không có quyền xem"
              text="Chỉ quản trị viên mới vào được khu vực này."
              iconName="shield"
            />
          }
          flush
        />
      </>
    );
  }

  return <>{children}</>;
}
