/* app/(shell)/queue/page.tsx — Việc cần làm, SUY RA từ dữ liệu thật.
 * ============================================================================
 *
 * Backend không có endpoint "hàng chờ". Nhưng ca khám còn `open` chính là việc
 * chưa xong, và `GET /encounters` đã trả đủ. Ca khám cũ nhất là ca tồn lâu nhất,
 * nên xếp cũ trước để việc quá hạn nổi lên đầu — không cần bịa mức độ ưu tiên.
 */

"use client";

import { useRouter } from "next/navigation";
import { Card, PageHead } from "@/components/ui/layout";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { CellPerson, Table } from "@/components/ui/table";
import { StaleChip } from "@/components/screens/chips";
import { formatDateTime, shortId } from "@/lib/format";
import { clinicianLabel, patientLabel, patientSubLabel } from "@/lib/people";
import { useAppState } from "@/providers/AppStateProvider";

const DAY_MS = 86400000;

export default function QueuePage() {
  const { loadEncounters } = useAppState();

  return (
    <>
      <PageHead
        title="Việc cần làm"
        sub="Ca khám còn mở, cũ nhất lên trước. Suy ra từ danh sách ca khám thật."
        actions={[
          <Btn key="refresh" label="Làm mới" icon="refresh" size="sm" onClick={() => void loadEncounters(true)} />,
        ]}
      />
      <Card body={<QueueBody />} flush />
    </>
  );
}

function QueueBody() {
  const router = useRouter();
  const { encountersLoading, encountersError, openEncounters, loadEncounters } = useAppState();

  if (encountersLoading) return <Skeleton lines={5} />;
  if (encountersError) {
    return (
      <ErrorState
        message={encountersError.message}
        status={encountersError.status}
        onRetry={() => void loadEncounters(true)}
      />
    );
  }

  const rows = openEncounters
    .slice()
    .sort((a, b) => new Date(a.occurred_at).getTime() - new Date(b.occurred_at).getTime());

  if (!rows.length) {
    return (
      <EmptyState
        title="Không còn ca khám nào đang mở"
        text="Mọi ca khám đã đóng. Ca mới sẽ tự hiện ở đây."
        iconName="check"
      />
    );
  }

  const now = Date.now();

  return (
    <Table
      columns={[
        { label: "Mã bệnh nhân" },
        { label: "Loại khám" },
        { label: "Mở từ" },
        { label: "Đã tồn" },
        { label: "", align: "right", sortable: false },
      ]}
      rows={rows.map((encounter) => [
        <CellPerson
          key="who"
          name={patientLabel(encounter)}
          sub={patientSubLabel(encounter) || `Ca ${shortId(encounter.id)}`}
        />,
        encounter.encounter_type || "—",
        formatDateTime(encounter.occurred_at),
        <StaleChip key="stale" days={Math.floor((now - new Date(encounter.occurred_at).getTime()) / DAY_MS)} />,
        <Btn
          key="open"
          label="Mở bàn làm việc"
          size="sm"
          onClick={() => router.push(`/encounters/${encodeURIComponent(encounter.id)}`)}
        />,
      ])}
    />
  );
}
