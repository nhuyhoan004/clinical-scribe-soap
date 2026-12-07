/* components/dialogs/AccountDrawer.tsx — ngăn kéo tài khoản ở góc phải dải trên. */

"use client";

import { useRouter } from "next/navigation";
import { Drawer } from "@/components/ui/overlay";
import { Avatar, Btn, Chip } from "@/components/ui/primitives";
import { DefList, DefRow } from "@/components/ui/lists";
import { formatDateTime } from "@/lib/format";
import { ROLE_LABELS } from "@/lib/constants";
import { closeLayers } from "@/lib/overlay";
import { apiBase } from "@/lib/api";
import { useUser } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";

export function AccountDrawer() {
  const user = useUser();
  const { signOut } = useAppState();
  const router = useRouter();

  return (
    <Drawer
      title="Tài khoản"
      body={
        <>
          <div style={{ display: "flex", alignItems: "center", gap: "12px", marginBottom: "18px" }}>
            <Avatar name={user.display_name} size="lg" />
            <div>
              <div style={{ fontWeight: 700 }}>{user.display_name}</div>
              <div className="card__sub">{user.email}</div>
              <div style={{ marginTop: "6px" }}>
                <Chip label={ROLE_LABELS[user.role] || user.role} tone="brand" />
              </div>
            </div>
          </div>

          <DefList>
            <DefRow label="Đăng nhập gần nhất" value={formatDateTime(user.last_login_at)} />
            <DefRow label="Máy chủ API" value={apiBase()} />
          </DefList>

          <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginTop: "18px" }}>
            <Btn
              label="Hồ sơ & cài đặt"
              icon="settings"
              onClick={() => {
                closeLayers();
                router.push("/settings");
              }}
            />
            <Btn label="Đăng xuất" variant="danger" icon="logout" onClick={() => void signOut()} />
          </div>
        </>
      }
    />
  );
}
