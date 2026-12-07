/* app/(shell)/encounters/page.tsx — màn hình Ca khám (DỮ LIỆU THẬT).
 * ============================================================================
 *
 * Danh sách, tab trạng thái, ô tìm và phân trang đều tính tại client từ
 * `GET /encounters`; backend chưa có tham số lọc nên không có gì để đẩy sang
 * server.
 */

"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Card, PageHead } from "@/components/ui/layout";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { CellPerson, Pager, Table, Tabs, Toolbar } from "@/components/ui/table";
import { GeneratingChip, StatusChip, TranscribingChip } from "@/components/screens/chips";
import { CreateEncounterDialog } from "@/components/dialogs/CreateEncounterDialog";
import { formatDateTime, shortId } from "@/lib/format";
import {
  nextEncounterSort,
  sortEncounters,
  type EncounterSort,
  type EncounterSortKey,
} from "@/lib/encounter-sort";
import { openOverlay, toast } from "@/lib/overlay";
import { PAGE_SIZE } from "@/lib/constants";
import { DEMO_TRANSCRIPT } from "@/lib/mock";
import * as api from "@/lib/api";
import { useAuth } from "@/providers/AuthProvider";
import { clinicianLabel, patientLabel, patientSubLabel } from "@/lib/people";
import { useAppState } from "@/providers/AppStateProvider";

type EncounterDateWindow = { fromAt: string; toAt: string };
type EncounterAgeFilter = "under_24h" | "days_1_2" | "days_3_7" | "over_7_days";

const AGE_FILTER_LABELS: Record<EncounterAgeFilter, string> = {
  under_24h: "Backlog dưới 24 giờ",
  days_1_2: "Backlog từ 1–2 ngày",
  days_3_7: "Backlog từ 3–7 ngày",
  over_7_days: "Backlog trên 7 ngày",
};

function isAgeFilter(value: string | null): value is EncounterAgeFilter {
  return value === "under_24h" || value === "days_1_2" || value === "days_3_7" || value === "over_7_days";
}

function validInstant(value: string | null): string | null {
  if (!value) return null;
  return Number.isNaN(new Date(value).getTime()) ? null : value;
}

function shortWindowLabel(window: EncounterDateWindow): string {
  const options: Intl.DateTimeFormatOptions = { day: "2-digit", month: "2-digit", year: "numeric" };
  const from = new Date(window.fromAt).toLocaleDateString("vi-VN", options);
  const inclusiveTo = new Date(new Date(window.toAt).getTime() - 1);
  const to = inclusiveTo.toLocaleDateString("vi-VN", options);
  return `Khoảng ${from}–${to}`;
}

export default function EncountersPage() {
  const router = useRouter();
  const { isAdmin } = useAuth();
  const { encounters, loadEncounters, search, setSearch, statusFilter, setStatusFilter, setPage } =
    useAppState();
  const [dateWindow, setDateWindow] = useState<EncounterDateWindow | null>(null);
  const [ageFilter, setAgeFilter] = useState<EncounterAgeFilter | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const status = params.get("status");
    if (status === "open" || status === "closed" || status === "cancelled") setStatusFilter(status);

    const fromAt = validInstant(params.get("from"));
    const toAt = validInstant(params.get("to"));
    setDateWindow(fromAt && toAt && new Date(fromAt) < new Date(toAt) ? { fromAt, toAt } : null);

    const age = params.get("age");
    setAgeFilter(isAgeFilter(age) ? age : null);
    setPage(1);
  }, [setPage, setStatusFilter]);

  const all = encounters || [];
  const openCount = all.filter((e) => e.status === "open").length;
  const closedCount = all.filter((e) => e.status === "closed").length;
  const cancelledCount = all.filter((e) => e.status === "cancelled").length;

  function clearAnalyticsFilters() {
    setDateWindow(null);
    setAgeFilter(null);
    const params = new URLSearchParams();
    if (statusFilter) params.set("status", statusFilter);
    const query = params.toString();
    router.replace(`/encounters${query ? `?${query}` : ""}`);
    setPage(1);
  }

  /**
   * Dựng một ca khám demo đủ dữ kiện để thử luồng sinh SOAP ngay.
   *
   * Chỉ dùng endpoint THẬT: POST /encounters rồi POST .../transcripts. Không có
   * đường tắt nào ghi trực tiếp vào CSDL.
   *
   * Lấy bệnh nhân từ `GET /patients`. Trước đây phải mượn `patient_id` của một ca
   * khám sẵn có — nghĩa là chưa có ca nào thì nút này không dùng được, đúng lúc
   * người ta cần nó nhất.
   */
  async function createDemoEncounter() {
    toast("Đang dựng ca khám demo…");

    let patientId: string;
    try {
      const listed = await api.patients();
      if (!listed.ok) {
        toast(await api.errorDetail(listed, "Không tải được danh sách bệnh nhân"));
        return;
      }
      const patients = await listed.json();
      if (!patients.length) {
        toast("Chưa có bệnh nhân nào. Chạy: docker compose exec backend python -m scripts.seed_demo");
        openOverlay(<CreateEncounterDialog />);
        return;
      }
      patientId = patients[0].id;
    } catch (error) {
      toast(`Không gọi được API: ${(error as Error).message}`);
      return;
    }

    try {
      const created = await api.createEncounter({
        patient_id: patientId,
        occurred_at: new Date().toISOString(),
        encounter_type: "Khám mới (demo)",
      });
      if (!created.ok) {
        toast(await api.errorDetail(created, "Không tạo được ca khám demo"));
        return;
      }

      const encounter = await created.json();
      const saved = await api.createTranscript(encounter.id, DEMO_TRANSCRIPT);
      if (!saved.ok) {
        await loadEncounters(true);
        router.push(`/encounters/${encodeURIComponent(encounter.id)}`);
        toast(await api.errorDetail(saved, "Tạo được ca khám nhưng không lưu được bản ghi"));
        return;
      }

      await loadEncounters(true);
      // Mở thẳng tab Soạn ghi chú: đó là chỗ bấm "Sinh bản nháp từ bản ghi".
      router.push(`/encounters/${encodeURIComponent(encounter.id)}?tab=note`);
      toast("Đã có ca khám demo kèm bản ghi. Bấm “Sinh bản nháp từ bản ghi” để thử.");
    } catch (error) {
      toast(`Không gọi được API: ${(error as Error).message}`);
    }
  }

  return (
    <>
      <PageHead
        title="Ca khám"
        sub={isAdmin ? "Toàn bộ ca khám trong hệ thống." : "Danh sách ca khám do bạn phụ trách."}
        actions={[
          <Btn key="refresh" label="Làm mới" icon="refresh" size="sm" onClick={() => void loadEncounters(true)} />,
          isAdmin ? null : (
            <Btn
              key="demo"
              label="Ca khám demo"
              size="sm"
              icon="copilot"
              onClick={() => void createDemoEncounter()}
            />
          ),
          isAdmin ? null : (
            <Btn
              key="create"
              label="Ca khám mới"
              variant="primary"
              size="sm"
              iconEnd="plus"
              onClick={() => openOverlay(<CreateEncounterDialog />)}
            />
          ),
        ].filter(Boolean)}
      />

      {/* Cụm Thống kê Mini Stat Cards */}
      <div className="stat-grid">
        <div className="stat-card">
          <div>
            <div className="stat-card__val">{all.length}</div>
            <div className="stat-card__lbl">Tổng số ca khám</div>
          </div>
          <div className="stat-card__icon">
            <Icon name="encounters" size={18} />
          </div>
        </div>

        <div className="stat-card stat-card--warn">
          <div>
            <div className="stat-card__val">{openCount}</div>
            <div className="stat-card__lbl">Ca đang mở (Chờ xử lý)</div>
          </div>
          <div className="stat-card__icon">
            <Icon name="alert" size={18} />
          </div>
        </div>

        <div className="stat-card stat-card--ok">
          <div>
            <div className="stat-card__val">{closedCount}</div>
            <div className="stat-card__lbl">Ca hoàn tất (Đã ký duyệt)</div>
          </div>
          <div className="stat-card__icon">
            <Icon name="checkCircle" size={18} />
          </div>
        </div>
      </div>

      <Card
        body={
          <>
            <Tabs
              items={[
                { key: "", label: "Tất cả", count: all.length },
                { key: "open", label: "Đang mở", count: openCount },
                { key: "closed", label: "Đã đóng", count: closedCount },
                { key: "cancelled", label: "Đã huỷ", count: cancelledCount },
              ]}
              activeKey={statusFilter}
              onPick={(key) => {
                setStatusFilter(key);
                setPage(1);
              }}
            />

            <Toolbar
              placeholder="Tìm theo tên bệnh nhân, mã hồ sơ hoặc mã ca khám…"
              value={search}
              onSearch={(value) => {
                setSearch(value);
                setPage(1);
              }}
              filters={
                dateWindow || ageFilter
                  ? [
                      <div className="encounter-query-filter" key="analytics-filter">
                        <Icon name="filter" size={13} />
                        <span>{ageFilter ? AGE_FILTER_LABELS[ageFilter] : shortWindowLabel(dateWindow!)}</span>
                        <button type="button" onClick={clearAnalyticsFilters} aria-label="Bỏ bộ lọc từ trang phân tích">
                          <Icon name="x" size={12} />
                        </button>
                      </div>,
                    ]
                  : undefined
              }
            />

            <EncounterBody dateWindow={dateWindow} ageFilter={ageFilter} />
          </>
        }
        flush
      />
    </>
  );
}

function EncounterBody({
  dateWindow,
  ageFilter,
}: {
  dateWindow: EncounterDateWindow | null;
  ageFilter: EncounterAgeFilter | null;
}) {
  const router = useRouter();
  const { isAdmin } = useAuth();
  const [sort, setSort] = useState<EncounterSort>({ key: "occurred_at", direction: "desc" });
  const {
    encounters,
    encountersLoading,
    encountersError,
    loadEncounters,
    search,
    statusFilter,
    page,
    setPage,
    generatingNoteEncounterIds,
    transcribingEncounterIds,
  } = useAppState();

  if (encountersLoading) return <Skeleton lines={6} />;
  if (encountersError) {
    return (
      <ErrorState
        message={encountersError.message}
        status={encountersError.status}
        onRetry={() => void loadEncounters(true)}
      />
    );
  }

  const all = encounters || [];
  if (!all.length) {
    return (
      <EmptyState
        title="Chưa có ca khám nào"
        text={
          isAdmin
            ? "Chưa có ca khám nào trong hệ thống. Ca khám được tạo qua API POST /encounters."
            : "Danh sách chỉ hiện ca khám do bạn phụ trách."
        }
      />
    );
  }

  const term = search.trim().toLowerCase();
  const filtered = all.filter((encounter) => {
    if (statusFilter && encounter.status !== statusFilter) return false;
    const occurredAt = new Date(encounter.occurred_at);
    if (dateWindow) {
      const instant = occurredAt.getTime();
      if (
        Number.isNaN(instant) ||
        instant < new Date(dateWindow.fromAt).getTime() ||
        instant >= new Date(dateWindow.toAt).getTime()
      ) {
        return false;
      }
    }
    if (ageFilter) {
      if (Number.isNaN(occurredAt.getTime())) return false;
      const ageDays = Math.max(0, (Date.now() - occurredAt.getTime()) / 86_400_000);
      if (ageFilter === "under_24h" && ageDays >= 1) return false;
      if (ageFilter === "days_1_2" && (ageDays < 1 || ageDays >= 3)) return false;
      if (ageFilter === "days_3_7" && (ageDays < 3 || ageDays >= 8)) return false;
      if (ageFilter === "over_7_days" && ageDays < 8) return false;
    }
    if (!term) return true;
    return [
      encounter.patient_identifier,
      encounter.patient_name,
      encounter.patient_id,
      encounter.id,
      encounter.encounter_type,
      encounter.clinician_name,
    ]
      .filter(Boolean)
      .some((field) => String(field).toLowerCase().includes(term));
  });

  if (!filtered.length) {
    return (
      <EmptyState
        title="Không có ca khám khớp bộ lọc"
        text="Đổi từ khoá, trạng thái hoặc bỏ bộ lọc từ trang phân tích."
        compact
        iconName="search"
      />
    );
  }

  const rows = sortEncounters(filtered, sort);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const current = Math.min(page, pages);
  const start = (current - 1) * PAGE_SIZE;

  return (
    <>
      <Table
        columns={[
          { key: "patient", label: "Mã bệnh nhân", sortable: true },
          { key: "type", label: "Loại khám", sortable: true },
          { key: "clinician", label: "Bác sĩ phụ trách", sortable: true },
          { key: "occurred_at", label: "Thời điểm", sortable: true },
          { key: "status", label: "Trạng thái", sortable: true },
          { label: "", align: "right", sortable: false },
        ]}
        sort={sort}
        onSort={(key) => {
          setSort((current) => nextEncounterSort(current, key as EncounterSortKey));
          setPage(1);
        }}
        rows={rows.slice(start, start + PAGE_SIZE).map((encounter) => [
          <CellPerson
            key="who"
            name={patientLabel(encounter)}
            sub={patientSubLabel(encounter) || `Ca ${shortId(encounter.id)}`}
          />,
          encounter.encounter_type || "—",
          clinicianLabel(encounter),
          formatDateTime(encounter.occurred_at),
          <div key="status" style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
            <StatusChip status={encounter.status} />
            {transcribingEncounterIds.includes(encounter.id) ? <TranscribingChip /> : null}
            {generatingNoteEncounterIds.includes(encounter.id) ? <GeneratingChip /> : null}
          </div>,
          <Btn
            key="open"
            label="Mở bàn làm việc"
            size="sm"
            onClick={() => router.push(`/encounters/${encodeURIComponent(encounter.id)}`)}
          />,
        ])}
      />
      <Pager page={current} pages={pages} onGo={setPage} />
    </>
  );
}
