"use client";

/* app/(shell)/page.tsx — màn hình Tổng quan.
 * ============================================================================
 */

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Card, Kpi, PageHead } from "@/components/ui/layout";
import { Banner, EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { PersonRow } from "@/components/ui/lists";
import { BarChart, type BarPoint } from "@/components/ui/chart";
import { CellPerson, Table } from "@/components/ui/table";
import { StaleChip, StatusChip } from "@/components/screens/chips";
import { CreateEncounterDialog } from "@/components/dialogs/CreateEncounterDialog";
import { formatDateTime, shortId } from "@/lib/format";
import { buildEncounterTrend, type EncounterTrendGranularity } from "@/lib/encounter-analytics";
import {
  nextEncounterSort,
  sortEncounters,
  type EncounterSort,
  type EncounterSortKey,
} from "@/lib/encounter-sort";
import { openOverlay } from "@/lib/overlay";
import { useUser } from "@/providers/AuthProvider";
import { clinicianLabel, patientLabel, patientSubLabel } from "@/lib/people";
import { useAppState } from "@/providers/AppStateProvider";

const DAY_MS = 86400000;

export default function OverviewPage() {
  const router = useRouter();
  const user = useUser();
  const {
    encounters,
    encountersLoading,
    encountersError,
    openEncounters,
    loadEncounters,
    disclaimer,
  } = useAppState();

  const all = encounters || [];
  const open = all.filter((encounter) => encounter.status === "open").length;
  const closed = all.filter((encounter) => encounter.status === "closed").length;
  const cancelled = all.filter((encounter) => encounter.status === "cancelled").length;
  const stale = openEncounters.filter(
    (encounter) => Date.now() - new Date(encounter.occurred_at).getTime() >= 2 * DAY_MS,
  ).length;
  const dash = encountersError ? "—" : null;

  return (
    <>
      <PageHead
        title={`Chào ${user.display_name.split(" ").pop()}`}
        sub="Tóm tắt khối lượng ghi chú lâm sàng của bạn hôm nay."
        actions={[
          <Btn key="refresh" label="Làm mới" icon="refresh" size="sm" onClick={() => void loadEncounters(true)} />,
          <Btn
            key="create"
            label="Ca khám mới"
            variant="primary"
            size="sm"
            iconEnd="plus"
            onClick={() => openOverlay(<CreateEncounterDialog />)}
          />,
        ]}
      />

      {disclaimer ? (
        <div style={{ marginBottom: "16px" }}>
          <Banner text={disclaimer} tone="info" title="Lưu ý an toàn:" />
        </div>
      ) : null}

      <div className="grid grid--kpi" style={{ marginBottom: "16px" }}>
        <Kpi
          icon="encounters"
          label="Ca khám đang mở"
          hint={encountersLoading ? "Đang tải…" : `Tổng ${all.length} ca khám`}
          value={dash || String(open)}
        />
        <Kpi
          icon="clock"
          label="Tồn quá 2 ngày"
          hint="Ca mở lâu nhất cần xử lý trước"
          value={dash || String(stale)}
        />
        <Kpi icon="check" label="Đã đóng" hint="Ca khám đã hoàn tất" value={dash || String(closed)} />
        <Kpi icon="x" label="Đã huỷ" hint="Ca khám bị huỷ" value={dash || String(cancelled)} />
      </div>

      <div className="grid grid--2-1" style={{ marginBottom: "16px" }}>
        <EncounterTrendCard />

        <Card
          head={{ icon: "queue", title: "Ca tồn lâu nhất", sub: "Ca còn mở, cũ trước", divided: true }}
          body={<OldestOpenList />}
          foot={<Btn label="Xem tất cả việc cần làm" variant="link" onClick={() => router.push("/queue")} />}
        />
      </div>

      <Card
        head={{
          title: "Ca khám gần đây",
          sub: "Dữ liệu trực tiếp từ API",
          tools: [
            <Btn key="all" label="Xem tất cả" variant="link" onClick={() => router.push("/encounters")} />,
          ],
          divided: true,
        }}
        body={<RecentEncounters />}
        flush
      />
    </>
  );
}

const TREND_OPTIONS: { key: EncounterTrendGranularity; label: string }[] = [
  { key: "day", label: "Ngày" },
  { key: "week", label: "Tuần" },
  { key: "month", label: "Tháng" },
];

/**
 * Một thẻ biểu đồ, ba độ zoom. Giữ `month` làm mặc định để không đổi góc nhìn
 * quen thuộc; bác sĩ có thể chuyển nhanh sang nhịp ngày hoặc tuần ngay tại thẻ.
 */
function EncounterTrendCard() {
  const { encounters, encountersLoading, encountersError, loadEncounters } = useAppState();
  const [granularity, setGranularity] = useState<EncounterTrendGranularity>("month");
  const trend = buildEncounterTrend(encounters || [], granularity);

  let body;

  if (encountersLoading) {
    body = <Skeleton lines={4} />;
  } else if (encountersError) {
    body = (
      <ErrorState
        message={encountersError.message}
        status={encountersError.status}
        onRetry={() => void loadEncounters(true)}
      />
    );
  } else if (!trend.points.some((point) => point.value > 0)) {
    body = (
      <EmptyState
        title={trend.emptyTitle}
        text="Tạo ca khám để biểu đồ có dữ liệu."
        compact
        iconName="chart"
      />
    );
  } else {
    body = <BarChart series={trend.points satisfies BarPoint[]} label={trend.ariaLabel} ticks={4} />;
  }

  return (
    <Card
      head={{
        icon: "chart",
        eyebrow: trend.eyebrow,
        title: trend.title,
        sub: "Đếm từ dữ liệu thật trong /encounters",
        tools: [
          <div
            className="segmented-control overview-period-control"
            role="group"
            aria-label="Chia biểu đồ ca khám theo khoảng thời gian"
            key="granularity"
          >
            {TREND_OPTIONS.map((option) => (
              <button
                type="button"
                className={`segmented-control__item${granularity === option.key ? " is-active" : ""}`}
                aria-pressed={granularity === option.key}
                onClick={() => setGranularity(option.key)}
                key={option.key}
              >
                {option.label}
              </button>
            ))}
          </div>,
        ],
      }}
      body={<div aria-live="polite">{body}</div>}
      flush
    />
  );
}

/** Năm ca khám còn mở lâu nhất — cùng nguồn với trang Việc cần làm. */
function OldestOpenList() {
  const { encountersLoading, openEncounters } = useAppState();

  if (encountersLoading) return <Skeleton lines={4} />;

  const rows = openEncounters
    .slice()
    .sort((a, b) => new Date(a.occurred_at).getTime() - new Date(b.occurred_at).getTime())
    .slice(0, 5);

  if (!rows.length) {
    return <EmptyState title="Không còn ca nào đang mở" compact iconName="check" />;
  }

  const now = Date.now();
  return (
    <>
      {rows.map((encounter) => (
        <PersonRow
          key={encounter.id}
          name={patientLabel(encounter)}
          sub={encounter.encounter_type || "—"}
          end={<StaleChip days={Math.floor((now - new Date(encounter.occurred_at).getTime()) / DAY_MS)} />}
        />
      ))}
    </>
  );
}

function RecentEncounters() {
  const router = useRouter();
  const { encounters, encountersLoading, encountersError, loadEncounters } = useAppState();
  const [sort, setSort] = useState<EncounterSort>({ key: "occurred_at", direction: "desc" });

  if (encountersLoading) return <Skeleton lines={4} />;
  if (encountersError) {
    return (
      <ErrorState
        message={encountersError.message}
        status={encountersError.status}
        onRetry={() => void loadEncounters(true)}
      />
    );
  }

  // Sort trên toàn bộ tập trước rồi mới lấy 5 dòng. Trước đây cắt 5 ca mới nhất
  // trước nên cả 5 đều có thể là “Đang mở”; bấm Trạng thái khi đó trông như
  // không hoạt động vì các ca “Đã đóng” đã bị loại khỏi tập từ trước.
  const rows = sortEncounters(encounters || [], sort).slice(0, 5);
  if (!rows.length) {
    return (
      <EmptyState
        title="Chưa có ca khám nào"
        text="Ca khám mới được tạo qua API POST /encounters."
        compact
      />
    );
  }

  return (
    <Table
      columns={[
        { key: "patient", label: "Mã bệnh nhân", sortable: true },
        { key: "type", label: "Loại khám", sortable: true },
        { key: "occurred_at", label: "Thời điểm", sortable: true },
        { key: "status", label: "Trạng thái", sortable: true },
        { label: "", align: "right", sortable: false },
      ]}
      sort={sort}
      onSort={(key) => setSort((current) => nextEncounterSort(current, key as EncounterSortKey))}
      rows={rows.map((encounter) => [
        <CellPerson
          key="who"
          name={patientLabel(encounter)}
          sub={patientSubLabel(encounter) || `Ca ${shortId(encounter.id)}`}
        />,
        encounter.encounter_type || "—",
        formatDateTime(encounter.occurred_at),
        <StatusChip key="status" status={encounter.status} />,
        <Btn
          key="open"
          label="Mở"
          size="sm"
          onClick={() => router.push(`/encounters/${encodeURIComponent(encounter.id)}`)}
        />,
      ])}
    />
  );
}
