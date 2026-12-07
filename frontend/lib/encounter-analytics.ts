/* lib/encounter-analytics.ts — gom ca khám thành các khoảng thời gian liên tục.
 * ============================================================================
 *
 * Tách khỏi component để quy tắc Ngày/Tuần/Tháng có thể kiểm thử độc lập. Mọi
 * phép tính dùng múi giờ local của trình duyệt: một ca lúc 00:15 phải thuộc ngày
 * mà bác sĩ nhìn thấy trên giao diện, không bị kéo sang ngày trước vì UTC.
 */

export type EncounterTrendGranularity = "day" | "week" | "month";

export type EncounterTrendPoint = {
  key: string;
  label: string;
  ariaLabel: string;
  value: number;
  peak: boolean;
};

export type EncounterTrend = {
  eyebrow: string;
  title: string;
  ariaLabel: string;
  emptyTitle: string;
  points: EncounterTrendPoint[];
};

type EncounterTime = { occurred_at: string };

const PERIODS: Record<
  EncounterTrendGranularity,
  Pick<EncounterTrend, "eyebrow" | "title" | "ariaLabel" | "emptyTitle"> & { count: number }
> = {
  day: {
    count: 7,
    eyebrow: "7 ngày gần nhất",
    title: "Ca khám theo ngày",
    ariaLabel: "Số ca khám trong 7 ngày gần nhất",
    emptyTitle: "Chưa có ca khám nào trong 7 ngày gần đây",
  },
  week: {
    count: 8,
    eyebrow: "8 tuần gần nhất",
    title: "Ca khám theo tuần",
    ariaLabel: "Số ca khám trong 8 tuần gần nhất",
    emptyTitle: "Chưa có ca khám nào trong 8 tuần gần đây",
  },
  month: {
    count: 8,
    eyebrow: "8 tháng gần nhất",
    title: "Ca khám theo tháng",
    ariaLabel: "Số ca khám trong 8 tháng gần nhất",
    emptyTitle: "Chưa có ca khám nào trong 8 tháng gần đây",
  },
};

function startOfPeriod(value: Date, granularity: EncounterTrendGranularity): Date {
  const date = new Date(value.getFullYear(), value.getMonth(), value.getDate());
  if (granularity === "week") {
    // Thứ Hai là đầu tuần trong ngữ cảnh làm việc tại Việt Nam.
    const daysSinceMonday = (date.getDay() + 6) % 7;
    date.setDate(date.getDate() - daysSinceMonday);
  } else if (granularity === "month") {
    date.setDate(1);
  }
  return date;
}

function shiftPeriod(value: Date, amount: number, granularity: EncounterTrendGranularity): Date {
  const date = new Date(value);
  if (granularity === "day") date.setDate(date.getDate() + amount);
  if (granularity === "week") date.setDate(date.getDate() + amount * 7);
  if (granularity === "month") date.setMonth(date.getMonth() + amount);
  return date;
}

function periodKey(value: Date, granularity: EncounterTrendGranularity): string {
  const start = startOfPeriod(value, granularity);
  return `${start.getFullYear()}-${start.getMonth() + 1}-${start.getDate()}`;
}

function shortDate(value: Date): string {
  return value.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}

function pointLabel(value: Date, granularity: EncounterTrendGranularity): string {
  if (granularity === "month") return `T${value.getMonth() + 1}`;
  return shortDate(value);
}

function pointAriaLabel(value: Date, granularity: EncounterTrendGranularity, count: number): string {
  if (granularity === "day") {
    const day = value.toLocaleDateString("vi-VN", {
      weekday: "long",
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    });
    return `${day}: ${count} ca khám`;
  }
  if (granularity === "week") {
    const end = shiftPeriod(value, 6, "day");
    return `Tuần ${shortDate(value)}–${end.toLocaleDateString("vi-VN")}: ${count} ca khám`;
  }
  return `Tháng ${value.getMonth() + 1}/${value.getFullYear()}: ${count} ca khám`;
}

/**
 * Dựng một chuỗi liên tục kết thúc ở khoảng hiện tại. Khoảng không có dữ liệu
 * vẫn được giữ với giá trị 0 để biểu đồ không bóp méo nhịp làm việc.
 */
export function buildEncounterTrend(
  encounters: readonly EncounterTime[],
  granularity: EncounterTrendGranularity,
  now: Date = new Date(),
): EncounterTrend {
  const config = PERIODS[granularity];
  const current = startOfPeriod(now, granularity);
  const starts = Array.from({ length: config.count }, (_, index) =>
    shiftPeriod(current, index - config.count + 1, granularity),
  );
  const counts = new Map(starts.map((start) => [periodKey(start, granularity), 0]));

  for (const encounter of encounters) {
    const occurredAt = new Date(encounter.occurred_at);
    if (Number.isNaN(occurredAt.getTime())) continue;
    const key = periodKey(occurredAt, granularity);
    const previous = counts.get(key);
    if (previous !== undefined) counts.set(key, previous + 1);
  }

  const points = starts.map((start, index) => {
    const key = periodKey(start, granularity);
    const value = counts.get(key) ?? 0;
    return {
      key,
      label: pointLabel(start, granularity),
      ariaLabel: pointAriaLabel(start, granularity, value),
      value,
      peak: index === starts.length - 1,
    };
  });

  return {
    eyebrow: config.eyebrow,
    title: config.title,
    ariaLabel: config.ariaLabel,
    emptyTitle: config.emptyTitle,
    points,
  };
}
