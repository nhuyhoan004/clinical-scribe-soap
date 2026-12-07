/* app/(shell)/admin/users/page.tsx — Quản lý tài khoản (DỮ LIỆU THẬT, chỉ quản trị viên). */

"use client";

import { useEffect } from "react";
import { Card, PageHead } from "@/components/ui/layout";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { Table } from "@/components/ui/table";
import { CreateUserDialog } from "@/components/dialogs/CreateUserDialog";
import { ROLE_LABELS } from "@/lib/constants";
import { formatDateTime } from "@/lib/format";
import { openOverlay, toast } from "@/lib/overlay";
import { useAuth } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";

export default function UsersPage() {
  const { user: currentUser } = useAuth();
  const { users, loadUsers, setUserActive, deleteUser } = useAppState();

  useEffect(() => {
    if (users.rows === null && !users.loading) void loadUsers();
  }, [users.rows, users.loading, loadUsers]);

  async function toggleActive(userId: string, next: boolean) {
    const error = await setUserActive(userId, next);
    if (error) toast(error);
  }

  async function remove(userId: string, displayName: string) {
    if (!window.confirm(`Xoá hẳn tài khoản "${displayName}"? Chỉ xoá được nếu tài khoản chưa có hoạt động gì.`)) return;
    const error = await deleteUser(userId);
    if (error) toast(error);
    else toast(`Đã xoá tài khoản ${displayName}`);
  }

  return (
    <>
      <PageHead
        title="Quản lý tài khoản"
        sub="Tạo tài khoản mới, khoá/mở khoá hoặc xoá tài khoản hiện có."
        actions={[
          <Btn
            key="create"
            label="Tạo tài khoản"
            icon="plus"
            variant="primary"
            size="sm"
            onClick={() => openOverlay(<CreateUserDialog />)}
          />,
        ]}
      />

      <Card
        body={
          users.loading ? (
            <Skeleton lines={6} />
          ) : users.error ? (
            <ErrorState message={users.error.message} status={users.error.status} onRetry={() => void loadUsers()} />
          ) : !users.rows?.length ? (
            <EmptyState title="Chưa có tài khoản nào" compact iconName="users" />
          ) : (
            <Table
              columns={[
                { label: "Tên hiển thị" },
                { label: "Email" },
                { label: "Vai trò" },
                { label: "Trạng thái" },
                { label: "Đăng nhập cuối" },
                { label: "", align: "right" },
              ]}
              rows={users.rows.map((row) => [
                row.display_name,
                row.email,
                ROLE_LABELS[row.role] || row.role,
                <Chip key="status" label={row.is_active ? "Đang hoạt động" : "Đã khoá"} tone={row.is_active ? "ok" : "danger"} />,
                row.last_login_at ? formatDateTime(row.last_login_at) : "Chưa đăng nhập",
                row.id === currentUser?.id ? (
                  "—"
                ) : (
                  <div key="actions" style={{ display: "flex", gap: "6px", justifyContent: "flex-end" }}>
                    <Btn label={row.is_active ? "Khoá" : "Mở khoá"} size="sm" onClick={() => void toggleActive(row.id, !row.is_active)} />
                    <Btn label="Xoá" size="sm" onClick={() => void remove(row.id, row.display_name)} />
                  </div>
                ),
              ])}
            />
          )
        }
        flush
      />
    </>
  );
}
