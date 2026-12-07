/* app/(shell)/admin/audit/page.tsx — Nhật ký kiểm toán (DỮ LIỆU THẬT, chỉ quản trị viên). */

"use client";

import { useEffect } from "react";
import { Card, PageHead } from "@/components/ui/layout";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { Table, Toolbar } from "@/components/ui/table";
import { AuditChip } from "@/components/screens/chips";
import { AUDIT_ACTIONS } from "@/lib/constants";
import { formatDateTime, shortId } from "@/lib/format";
import { useAppState } from "@/providers/AppStateProvider";

export default function AuditPage() {
  const { audit, setAuditAction, setAuditLimit, loadAudit } = useAppState();

  // Lần đầu vào trang thì phải tự nạp: trước đây chỉ nút "Làm mới" và bộ lọc gọi
  // loadAudit(), nên màn hình luôn hiện "Chưa có sự kiện nào".
  useEffect(() => {
    if (audit.rows === null && !audit.loading) void loadAudit();
  }, [audit.rows, audit.loading, loadAudit]);

  return (
    <>
      <PageHead
        title="Nhật ký kiểm toán"
        sub="Sự kiện bảo mật ghi nhận ở phía máy chủ."
        actions={[<Btn key="refresh" label="Làm mới" icon="refresh" size="sm" onClick={() => void loadAudit()} />]}
      />

      <Card
        body={
          <>
            <Toolbar
              filters={[
                <select
                  key="action"
                  className="select"
                  style={{ maxWidth: "230px" }}
                  aria-label="Lọc theo hành động"
                  value={audit.action}
                  onChange={(event) => {
                    setAuditAction(event.target.value);
                    void loadAudit();
                  }}
                >
                  {AUDIT_ACTIONS.map((option) => (
                    <option value={option.value} key={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>,
                <select
                  key="limit"
                  className="select"
                  style={{ maxWidth: "150px" }}
                  aria-label="Số dòng"
                  value={String(audit.limit)}
                  onChange={(event) => {
                    setAuditLimit(Number(event.target.value));
                    void loadAudit();
                  }}
                >
                  {[25, 50, 100, 200].map((n) => (
                    <option value={String(n)} key={n}>{`${n} dòng`}</option>
                  ))}
                </select>,
              ]}
            />
            <AuditBody />
          </>
        }
        flush
      />
    </>
  );
}

function AuditBody() {
  const { audit, loadAudit } = useAppState();

  if (audit.loading) return <Skeleton lines={6} />;
  if (audit.error) {
    return <ErrorState message={audit.error.message} status={audit.error.status} onRetry={() => void loadAudit()} />;
  }

  const rows = audit.rows || [];
  if (!rows.length) {
    return (
      <EmptyState
        title="Chưa có sự kiện nào"
        text="Không có bản ghi khớp bộ lọc hiện tại."
        compact
        iconName="audit"
      />
    );
  }

  return (
    <Table
      columns={[
        { label: "Thời điểm" },
        { label: "Hành động" },
        { label: "Người thực hiện" },
        { label: "Đối tượng" },
        { label: "Địa chỉ IP" },
      ]}
      rows={rows.map((row) => [
        formatDateTime(row.created_at),
        <AuditChip key="action" action={row.action} />,
        shortId(row.actor_user_id) || "—",
        row.target_type ? `${row.target_type} ${shortId(row.target_id)}` : "—",
        row.ip_address || "—",
      ])}
    />
  );
}
