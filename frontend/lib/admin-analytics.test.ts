import assert from "node:assert/strict";
import test from "node:test";
import { buildAdminAnalyticsWindow, buildAdminStatusTrend } from "./admin-analytics.ts";

test("cửa sổ ngày có đủ 14 ngày local và dùng mốc cuối loại trừ", () => {
  const anchor = new Date(2026, 7, 31, 18, 30);
  const window = buildAdminAnalyticsWindow("day", anchor);
  const from = new Date(window.fromAt);
  const to = new Date(window.toAt);

  assert.equal(from.getFullYear(), 2026);
  assert.equal(from.getMonth(), 7);
  assert.equal(from.getDate(), 18);
  assert.equal(from.getHours(), 0);
  assert.equal(to.getDate(), 1);
  assert.equal(to.getMonth(), 8);
  assert.equal(to.getHours(), 0);
  assert.equal(window.eyebrow, "14 ngày gần nhất");
});

test("xu hướng trạng thái giữ kỳ rỗng và không gọi trạng thái lạ là thất bại", () => {
  const trend = buildAdminStatusTrend(
    [
      { occurred_at: "2026-08-31T08:00:00", status: "open" },
      { occurred_at: "2026-08-31T09:00:00", status: "closed" },
      { occurred_at: "2026-08-31T10:00:00", status: "cancelled" },
      { occurred_at: "2026-08-31T11:00:00", status: "future_status" },
      { occurred_at: "không-phải-ngày", status: "open" },
    ],
    "day",
    new Date(2026, 7, 31, 18),
  );

  assert.equal(trend.length, 14);
  assert.equal(trend.at(-2)?.total, 0);
  assert.deepEqual(
    {
      open: trend.at(-1)?.open,
      closed: trend.at(-1)?.closed,
      cancelled: trend.at(-1)?.cancelled,
      total: trend.at(-1)?.total,
    },
    { open: 1, closed: 1, cancelled: 1, total: 3 },
  );
});

test("tuần bắt đầu vào thứ Hai và drill-down trả đúng biên kỳ", () => {
  const trend = buildAdminStatusTrend(
    [
      { occurred_at: "2026-08-30T10:00:00", status: "closed" },
      { occurred_at: "2026-08-31T10:00:00", status: "open" },
    ],
    "week",
    new Date(2026, 7, 31, 18),
  );
  const previous = trend.at(-2);
  const current = trend.at(-1);

  assert.equal(previous?.closed, 1);
  assert.equal(current?.open, 1);
  assert.equal(new Date(current?.fromAt || 0).getDay(), 1);
  assert.equal(new Date(current?.toAt || 0).getDay(), 1);
  assert.match(current?.ariaLabel || "", /1 đang mở/);
});

test("12 tháng đi qua ranh giới năm mà không gộp nhầm", () => {
  const trend = buildAdminStatusTrend(
    [
      { occurred_at: "2025-12-20T10:00:00", status: "closed" },
      { occurred_at: "2026-01-02T10:00:00", status: "open" },
    ],
    "month",
    new Date(2026, 0, 15, 18),
  );

  assert.deepEqual(trend.slice(-2).map((point) => point.total), [1, 1]);
  assert.equal(trend.at(-1)?.rangeLabel, "Tháng 1/2026");
});
