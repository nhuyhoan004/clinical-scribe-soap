/* app/(shell)/admin/analytics/page.tsx — bảng điều hành vận hành không PHI. */

"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Card, PageHead } from "@/components/ui/layout";
import { StackedStatusChart, type ChartEncounterStatus } from "@/components/ui/chart";
import { Icon, type IconName } from "@/components/ui/Icon";
import { Btn } from "@/components/ui/primitives";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import {
  buildAdminAnalyticsWindow,
  buildAdminStatusTrend,
  type AdminAnalyticsGranularity,
  type AdminStatusTrendPoint,
} from "@/lib/admin-analytics";
import * as api from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { AdminAnalytics, ApiError } from "@/lib/types";
import { useAppState } from "@/providers/AppStateProvider";

const GRANULARITIES: { key: AdminAnalyticsGranularity; label: string }[] = [
  { key: "day", label: "Ngày" },
  { key: "week", label: "Tuần" },
  { key: "month", label: "Tháng" },
];

const FAILURE_REASON_LABELS: Record<string, string> = {
  worker_lease_expired: "Hết thời gian xử lý",
  provider_unavailable: "Dịch vụ phiên âm không khả dụng",
  recording_missing: "Không tìm thấy tệp ghi âm",
  recording_incomplete: "Tệp ghi âm chưa hoàn chỉnh",
};

type BacklogKey = "under_24h" | "days_1_2" | "days_3_7" | "over_7_days";

function percent(value: number, total: number): number {
  return total ? Math.round((value / total) * 100) : 0;
}

function MetricCard({
  label,
  hint,
  value,
  icon,
  tone = "",
  onClick,
}: {
  label: string;
  hint: string;
  value: number;
  icon: IconName;
  tone?: "open" | "cancelled" | "failed" | "";
  onClick?: () => void;
}) {
  const content = (
    <>
      <span className="analytics-kpi__copy">
        <span className="analytics-kpi__label">{label}</span>
        <strong className="analytics-kpi__value">{value.toLocaleString("vi-VN")}</strong>
        <span className="analytics-kpi__hint">{hint}</span>
      </span>
      <span className="analytics-kpi__icon" aria-hidden="true">
        <Icon name={icon} size={19} />
      </span>
    </>
  );
  const className = `analytics-kpi${tone ? ` analytics-kpi--${tone}` : ""}`;

  if (!onClick) return <div className={className}>{content}</div>;

  return (
    <button
      type="button"
      className={`${className} analytics-kpi--interactive`}
      onClick={onClick}
      aria-label={`${label}: ${value}. ${hint} Mở danh sách đã lọc.`}
    >
      {content}
    </button>
  );
}

export default function AdminAnalyticsPage() {
  const router = useRouter();
  const { encounters, encountersLoading, encountersError, loadEncounters } = useAppState();
  const [granularity, setGranularity] = useState<AdminAnalyticsGranularity>("day");
  const [anchor, setAnchor] = useState(() => new Date());
  const [analytics, setAnalytics] = useState<AdminAnalytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const analysisWindow = useMemo(
    () => buildAdminAnalyticsWindow(granularity, anchor),
    [granularity, anchor],
  );
  const trend = useMemo(
    () => buildAdminStatusTrend(encounters || [], granularity, anchor),
    [encounters, granularity, anchor],
  );

  useEffect(() => {
    let ignore = false;
    setLoading(true);
    setError(null);
    setAnalytics((current) => {
      if (
        current &&
        new Date(current.from_at).getTime() === new Date(analysisWindow.fromAt).getTime() &&
        new Date(current.to_at).getTime() === new Date(analysisWindow.toAt).getTime()
      ) {
        return current;
      }
      return null;
    });

    void (async () => {
      try {
        const response = await api.adminAnalytics({
          fromAt: analysisWindow.fromAt,
          toAt: analysisWindow.toAt,
        });
        if (!response.ok) {
          const message = await api.errorDetail(response, "Không tải được số liệu vận hành");
          if (!ignore) setError({ message, status: response.status });
          return;
        }
        const body = (await response.json()) as AdminAnalytics;
        if (!ignore) setAnalytics(body);
      } catch (caught) {
        if (!ignore) setError({ status: 0, message: `Không gọi được API: ${(caught as Error).message}` });
      } finally {
        if (!ignore) setLoading(false);
      }
    })();

    return () => {
      ignore = true;
    };
  }, [analysisWindow.fromAt, analysisWindow.toAt, anchor]);

  function openEncounterList(
    status?: ChartEncounterStatus,
    fromAt = analysisWindow.fromAt,
    toAt = analysisWindow.toAt,
  ) {
    const params = new URLSearchParams({ from: fromAt, to: toAt });
    if (status) params.set("status", status);
    router.push(`/encounters?${params.toString()}`);
  }

  function openBacklog(age: BacklogKey) {
    const params = new URLSearchParams({ status: "open", age });
    router.push(`/encounters?${params.toString()}`);
  }

  function selectTrend(point: AdminStatusTrendPoint, status: ChartEncounterStatus) {
    openEncounterList(status, point.fromAt, point.toAt);
  }

  function refresh() {
    setAnchor(new Date());
    void loadEncounters(true);
  }

  const statusCounts = analytics?.encounters;
  const flowStages = analytics
    ? [
        { key: "created", label: "Tạo ca", detail: "Ca trong khoảng", value: analytics.flow.encounters, icon: "encounters" },
        { key: "source", label: "Có nguồn", detail: "Bản ghi sẵn sàng", value: analytics.flow.ready_sources, icon: "transcript" },
        { key: "draft", label: "Có bản nháp", detail: "SOAP đã được tạo", value: analytics.flow.drafted, icon: "note" },
        { key: "signed", label: "Đã ký", detail: "Bác sĩ đã duyệt", value: analytics.flow.signed, icon: "sign" },
      ]
    : [];
  const backlogRows: { key: BacklogKey; label: string; value: number }[] = analytics
    ? [
        { key: "under_24h", label: "Dưới 24 giờ", value: analytics.backlog.under_24h },
        { key: "days_1_2", label: "Từ 1–2 ngày", value: analytics.backlog.days_1_2 },
        { key: "days_3_7", label: "Từ 3–7 ngày", value: analytics.backlog.days_3_7 },
        { key: "over_7_days", label: "Trên 7 ngày", value: analytics.backlog.over_7_days },
      ]
    : [];
  const maxFailure = Math.max(...(analytics?.failure_reasons.map((item) => item.count) || []), 1);

  return (
    <>
      <PageHead
        title="Phân tích vận hành"
        sub="Theo dõi dòng xử lý và điểm nghẽn bằng số liệu tổng hợp; không hiển thị nội dung lâm sàng."
        actions={[<Btn key="refresh" label="Làm mới" icon="refresh" size="sm" onClick={refresh} />]}
      />

      <section className="analytics-controls" aria-label="Khoảng phân tích">
        <div>
          <div className="analytics-controls__eyebrow">{analysisWindow.eyebrow}</div>
          <div className="analytics-controls__range">{analysisWindow.label}</div>
        </div>
        <div className="analytics-controls__end">
          {analytics ? (
            <span className="analytics-controls__updated">Cập nhật {formatDateTime(analytics.generated_at)}</span>
          ) : null}
          <div className="segmented-control" role="group" aria-label="Chia số liệu theo">
            {GRANULARITIES.map((item) => (
              <button
                key={item.key}
                type="button"
                className={`segmented-control__item${granularity === item.key ? " is-active" : ""}`}
                aria-pressed={granularity === item.key}
                onClick={() => setGranularity(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </section>

      {loading && !analytics ? (
        <Card body={<Skeleton lines={5} />} />
      ) : error && !analytics ? (
        <Card body={<ErrorState message={error.message} status={error.status} onRetry={refresh} />} />
      ) : analytics && statusCounts ? (
        <div className="stack">
          {error ? (
            <div className="analytics-stale-note" role="status">
              Đang hiển thị lần cập nhật gần nhất. {error.message}
            </div>
          ) : null}

          <div className="analytics-kpi-grid">
            <MetricCard
              label="Tổng ca khám"
              hint="Trong khoảng đã chọn"
              value={statusCounts.total}
              icon="encounters"
              onClick={() => openEncounterList()}
            />
            <MetricCard
              label="Đang mở"
              hint="Còn chờ xử lý"
              value={statusCounts.open}
              icon="clock"
              tone="open"
              onClick={() => openEncounterList("open")}
            />
            <MetricCard
              label="Đã đóng"
              hint="Ca đã hoàn tất"
              value={statusCounts.closed}
              icon="checkCircle"
              onClick={() => openEncounterList("closed")}
            />
            <MetricCard
              label="Đã huỷ"
              hint="Không tính là lỗi xử lý"
              value={statusCounts.cancelled}
              icon="x"
              tone="cancelled"
              onClick={() => openEncounterList("cancelled")}
            />
            <MetricCard
              label="Lỗi phiên âm"
              hint="Job ghi âm cần kiểm tra"
              value={analytics.pipeline.failed}
              icon="alert"
              tone="failed"
            />
          </div>

          <div className="grid grid--2-1">
            <Card
              head={{
                icon: "chart",
                eyebrow: analysisWindow.eyebrow,
                title: "Trạng thái ca khám",
                sub: "Bấm vào một phần màu để mở đúng kỳ và trạng thái trong danh sách ca khám.",
              }}
              body={
                encountersLoading ? (
                  <Skeleton lines={5} />
                ) : encountersError ? (
                  <ErrorState
                    message={encountersError.message}
                    status={encountersError.status}
                    onRetry={() => void loadEncounters(true)}
                  />
                ) : trend.some((point) => point.total > 0) ? (
                  <>
                    <div className="analytics-legend" aria-label="Chú giải trạng thái">
                      <button type="button" onClick={() => openEncounterList("closed")}>
                        <span className="analytics-dot analytics-dot--closed" />Đã đóng
                      </button>
                      <button type="button" onClick={() => openEncounterList("open")}>
                        <span className="analytics-dot analytics-dot--open" />Đang mở
                      </button>
                      <button type="button" onClick={() => openEncounterList("cancelled")}>
                        <span className="analytics-dot analytics-dot--cancelled" />Đã huỷ
                      </button>
                    </div>
                    <StackedStatusChart
                      series={trend}
                      label={`Trạng thái ca khám ${analysisWindow.ariaLabel}`}
                      onSelect={selectTrend}
                    />
                  </>
                ) : (
                  <EmptyState
                    title="Chưa có ca khám trong khoảng này"
                    text="Chọn cách chia khác hoặc quay lại sau khi hệ thống có dữ liệu."
                    compact
                    iconName="chart"
                  />
                )
              }
            />

            <Card
              head={{
                icon: "mic",
                eyebrow: analysisWindow.eyebrow,
                title: "Sức khoẻ phiên âm",
                sub: "Chỉ tính các job ghi âm được tạo trong khoảng.",
              }}
              body={
                analytics.pipeline.total ? (
                  <div className="analytics-pipeline">
                    <div
                      className="analytics-pipeline__bar"
                      role="img"
                      aria-label={`${analytics.pipeline.succeeded} hoàn tất, ${analytics.pipeline.processing} đang xử lý, ${analytics.pipeline.queued} đang chờ, ${analytics.pipeline.failed} lỗi`}
                    >
                      {(["succeeded", "processing", "queued", "failed"] as const).map((key) =>
                        analytics.pipeline[key] ? (
                          <span
                            key={key}
                            className={`analytics-pipeline__segment analytics-pipeline__segment--${key}`}
                            style={{ width: `${(analytics.pipeline[key] / analytics.pipeline.total) * 100}%` }}
                            title={`${analytics.pipeline[key]} job`}
                          />
                        ) : null,
                      )}
                    </div>
                    <div className="analytics-pipeline__rate">
                      <strong>{percent(analytics.pipeline.succeeded, analytics.pipeline.total)}%</strong>
                      <span>phiên âm hoàn tất</span>
                    </div>
                    <div className="analytics-list">
                      {[
                        { key: "succeeded", label: "Phiên âm xong", value: analytics.pipeline.succeeded },
                        { key: "processing", label: "Đang phiên âm", value: analytics.pipeline.processing },
                        { key: "queued", label: "Đang chờ", value: analytics.pipeline.queued },
                        { key: "failed", label: "Lỗi phiên âm", value: analytics.pipeline.failed },
                      ].map((row) => (
                        <div key={row.key} className="analytics-list__row">
                          <span><i className={`analytics-dot analytics-dot--${row.key}`} />{row.label}</span>
                          <strong>{row.value.toLocaleString("vi-VN")}</strong>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <EmptyState
                    title="Chưa có job phiên âm"
                    text="Ca tạo từ transcript văn bản vẫn được tính ở luồng xử lý bên dưới."
                    compact
                    iconName="mic"
                  />
                )
              }
            />
          </div>

          <Card
            head={{
              icon: "fwd",
              eyebrow: analysisWindow.eyebrow,
              title: "Dòng chảy ca khám",
              sub: "Tỷ lệ ca đã đạt từng dấu mốc; nguồn có thể là transcript văn bản hoặc ghi âm.",
            }}
            body={
              <div className="analytics-flow">
                {flowStages.map((stage, index) => (
                  <div className="analytics-flow__step" key={stage.key}>
                    <div className="analytics-flow__marker">
                      <Icon name={stage.icon} size={18} />
                    </div>
                    <div className="analytics-flow__copy">
                      <span>{stage.label}</span>
                      <strong>{stage.value.toLocaleString("vi-VN")}</strong>
                      <small>
                        {percent(stage.value, analytics.flow.encounters)}% · {stage.detail}
                      </small>
                    </div>
                    {index < flowStages.length - 1 ? <span className="analytics-flow__connector" /> : null}
                  </div>
                ))}
              </div>
            }
          />

          <div className="grid grid--halves">
            <Card
              head={{
                icon: "clock",
                eyebrow: "Ảnh chụp hiện tại",
                title: "Tuổi backlog đang mở",
                sub: "Không phụ thuộc khoảng phân tích. Bấm một hàng để xem các ca tương ứng.",
              }}
              body={
                analytics.backlog.total_open ? (
                  <div className="analytics-bars">
                    {backlogRows.map((row) => (
                      <button
                        type="button"
                        key={row.key}
                        className="analytics-bar-row"
                        onClick={() => openBacklog(row.key)}
                      >
                        <span className="analytics-bar-row__head">
                          <span>{row.label}</span>
                          <strong>{row.value.toLocaleString("vi-VN")}</strong>
                        </span>
                        <span className="analytics-bar-row__track">
                          <span style={{ width: `${percent(row.value, analytics.backlog.total_open)}%` }} />
                        </span>
                      </button>
                    ))}
                    <div className="analytics-bars__foot">
                      Tổng backlog: <strong>{analytics.backlog.total_open.toLocaleString("vi-VN")} ca</strong>
                    </div>
                  </div>
                ) : (
                  <EmptyState title="Không có backlog" text="Hiện không còn ca nào đang mở." compact iconName="checkCircle" />
                )
              }
            />

            <Card
              head={{
                icon: "alert",
                eyebrow: analysisWindow.eyebrow,
                title: "Nguyên nhân lỗi phiên âm",
                sub: "Mã lỗi kỹ thuật đã được gom nhóm; không hiển thị tên tệp hay nội dung ghi âm.",
              }}
              body={
                analytics.failure_reasons.length ? (
                  <div className="analytics-bars analytics-bars--danger">
                    {analytics.failure_reasons.map((reason) => (
                      <div className="analytics-bar-row is-static" key={reason.code}>
                        <span className="analytics-bar-row__head">
                          <span>{FAILURE_REASON_LABELS[reason.code] || reason.code.replaceAll("_", " ")}</span>
                          <strong>{reason.count.toLocaleString("vi-VN")}</strong>
                        </span>
                        <span className="analytics-bar-row__track">
                          <span style={{ width: `${(reason.count / maxFailure) * 100}%` }} />
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    title="Không ghi nhận lỗi phiên âm"
                    text="Không có job ghi âm thất bại trong khoảng đang xem."
                    compact
                    iconName="checkCircle"
                  />
                )
              }
            />
          </div>
        </div>
      ) : null}
    </>
  );
}
