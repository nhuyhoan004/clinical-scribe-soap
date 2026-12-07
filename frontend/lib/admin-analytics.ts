/* lib/admin-analytics.ts — quy tắc thời gian cho bảng điều hành quản trị.
 * ============================================================================
 *
 * Dashboard vận hành dùng ngày local của trình duyệt. Điều này đặc biệt quan
 * trọng ở Việt Nam: 00:15 ngày mới không được rơi vào cột ngày hôm trước chỉ vì
 * API và CSDL lưu timestamp theo UTC.
 */

import type { Encounter, EncounterStatus } from "./types";

export type AdminAnalyticsGranularity = "day" | "week" | "month";

export type AdminAnalyticsWindow = {
  fromAt: string;
  toAt: string;
  eyebrow: string;
  label: string;
  ariaLabel: string;
};

export type AdminStatusTrendPoint = {
  key: string;
  label: string;
  rangeLabel: string;
  fromAt: string;
  toAt: string;
  open: number;
  closed: number;
  cancelled: number;
  total: number;
  ariaLabel: string;
};

type PeriodConfig = {
  count: number;
  eyebrow: string;
  ariaLabel: string;
};

const PERIODS: Record<AdminAnalyticsGranularity, PeriodConfig> = {
  day: { count: 14, eyebrow: "14 ngày gần nhất", ariaLabel: "theo ngày trong 14 ngày gần nhất" },
  week: { count: 12, eyebrow: "12 tuần gần nhất", ariaLabel: "theo tuần trong 12 tuần gần nhất" },
  month: { count: 12, eyebrow: "12 tháng gần nhất", ariaLabel: "theo tháng trong 12 tháng gần nhất" },
};

function startOfPeriod(value: Date, granularity: AdminAnalyticsGranularity): Date {
  const start = new Date(value.getFullYear(), value.getMonth(), value.getDate());
  if (granularity === "week") {
    // Tuần làm việc tại Việt Nam bắt đầu vào thứ Hai.
    start.setDate(start.getDate() - ((start.getDay() + 6) % 7));
  } else if (granularity === "month") {
    start.setDate(1);
  }
  return start;
}

function shiftPeriod(value: Date, amount: number, granularity: AdminAnalyticsGranularity): Date {
  const shifted = new Date(value);
  if (granularity === "day") shifted.setDate(shifted.getDate() + amount);
  if (granularity === "week") shifted.setDate(shifted.getDate() + amount * 7);
  if (granularity === "month") shifted.setMonth(shifted.getMonth() + amount);
  return shifted;
}

function keyOf(value: Date): string {
  return `${value.getFullYear()}-${value.getMonth() + 1}-${value.getDate()}`;
}

function shortDate(value: Date): string {
  return value.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}

function longDate(value: Date): string {
  return value.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit", year: "numeric" });
}

function labelOf(start: Date, granularity: AdminAnalyticsGranularity): string {
  if (granularity === "month") return `T${start.getMonth() + 1}`;
  if (granularity === "week") return shortDate(start);
  return start.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}

function rangeLabelOf(start: Date, end: Date, granularity: AdminAnalyticsGranularity): string {
  const inclusiveEnd = new Date(end);
  inclusiveEnd.setMilliseconds(inclusiveEnd.getMilliseconds() - 1);
  if (granularity === "day") return longDate(start);
  if (granularity === "month") return `Tháng ${start.getMonth() + 1}/${start.getFullYear()}`;
  return `${shortDate(start)}–${longDate(inclusiveEnd)}`;
}

/** Khoảng [fromAt, toAt) gồm đủ các kỳ gần nhất và cả kỳ hiện tại. */
export function buildAdminAnalyticsWindow(
  granularity: AdminAnalyticsGranularity,
  anchor: Date = new Date(),
): AdminAnalyticsWindow {
  const config = PERIODS[granularity];
  const current = startOfPeriod(anchor, granularity);
  const from = shiftPeriod(current, 1 - config.count, granularity);
  const to = shiftPeriod(current, 1, granularity);
  const inclusiveEnd = new Date(to);
  inclusiveEnd.setMilliseconds(inclusiveEnd.getMilliseconds() - 1);

  return {
    fromAt: from.toISOString(),
    toAt: to.toISOString(),
    eyebrow: config.eyebrow,
    label: `${longDate(from)}–${longDate(inclusiveEnd)}`,
    ariaLabel: config.ariaLabel,
  };
}

/**
 * Gom ca khám thành cột trạng thái liên tục. Các kỳ rỗng vẫn có mặt để đường
 * thời gian không bị bóp méo; trạng thái lạ không bị gán nhầm thành “thất bại”.
 */
export function buildAdminStatusTrend(
  encounters: readonly Pick<Encounter, "occurred_at" | "status">[],
  granularity: AdminAnalyticsGranularity,
  anchor: Date = new Date(),
): AdminStatusTrendPoint[] {
  const config = PERIODS[granularity];
  const current = startOfPeriod(anchor, granularity);
  const starts = Array.from({ length: config.count }, (_, index) =>
    shiftPeriod(current, index - config.count + 1, granularity),
  );
  const buckets = new Map<string, { open: number; closed: number; cancelled: number }>(
    starts.map((start) => [keyOf(start), { open: 0, closed: 0, cancelled: 0 }]),
  );

  for (const encounter of encounters) {
    const occurredAt = new Date(encounter.occurred_at);
    if (Number.isNaN(occurredAt.getTime())) continue;
    const bucket = buckets.get(keyOf(startOfPeriod(occurredAt, granularity)));
    if (!bucket || !isKnownStatus(encounter.status)) continue;
    bucket[encounter.status] += 1;
  }

  return starts.map((start) => {
    const end = shiftPeriod(start, 1, granularity);
    const counts = buckets.get(keyOf(start)) ?? { open: 0, closed: 0, cancelled: 0 };
    const total = counts.open + counts.closed + counts.cancelled;
    const rangeLabel = rangeLabelOf(start, end, granularity);
    return {
      key: keyOf(start),
      label: labelOf(start, granularity),
      rangeLabel,
      fromAt: start.toISOString(),
      toAt: end.toISOString(),
      ...counts,
      total,
      ariaLabel: `${rangeLabel}: ${counts.open} đang mở, ${counts.closed} đã đóng, ${counts.cancelled} đã huỷ`,
    };
  });
}

function isKnownStatus(status: EncounterStatus): status is "open" | "closed" | "cancelled" {
  return status === "open" || status === "closed" || status === "cancelled";
}
