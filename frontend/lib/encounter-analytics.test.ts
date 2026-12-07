import assert from "node:assert/strict";
import test from "node:test";
import { buildEncounterTrend } from "./encounter-analytics.ts";

test("chế độ ngày giữ đủ 7 ngày và bỏ ca nằm ngoài cửa sổ", () => {
  const trend = buildEncounterTrend(
    [
      { occurred_at: "2026-08-31T08:00:00" },
      { occurred_at: "2026-08-30T09:00:00" },
      { occurred_at: "2026-08-30T16:00:00" },
      { occurred_at: "2026-08-24T12:00:00" },
      { occurred_at: "không-phải-ngày" },
    ],
    "day",
    new Date(2026, 7, 31, 18),
  );

  assert.equal(trend.points.length, 7);
  assert.deepEqual(
    trend.points.map((point) => point.value),
    [0, 0, 0, 0, 0, 2, 1],
  );
  assert.equal(trend.points.at(-1)?.peak, true);
  assert.equal(trend.eyebrow, "7 ngày gần nhất");
});

test("chế độ tuần dùng thứ Hai làm đầu tuần", () => {
  const trend = buildEncounterTrend(
    [
      { occurred_at: "2026-08-30T10:00:00" }, // Chủ Nhật, tuần trước.
      { occurred_at: "2026-08-31T10:00:00" }, // Thứ Hai, tuần hiện tại.
      { occurred_at: "2026-09-02T10:00:00" },
    ],
    "week",
    new Date(2026, 8, 2, 18),
  );

  assert.equal(trend.points.length, 8);
  assert.deepEqual(trend.points.slice(-2).map((point) => point.value), [1, 2]);
  assert.equal(trend.title, "Ca khám theo tuần");
});

test("chế độ tháng đi qua ranh giới năm mà không gộp nhầm", () => {
  const trend = buildEncounterTrend(
    [
      { occurred_at: "2025-12-20T10:00:00" },
      { occurred_at: "2026-01-02T10:00:00" },
      { occurred_at: "2026-01-10T10:00:00" },
    ],
    "month",
    new Date(2026, 0, 15, 18),
  );

  assert.deepEqual(trend.points.slice(-2).map((point) => point.value), [1, 2]);
  assert.match(trend.points.at(-1)?.ariaLabel || "", /Tháng 1\/2026: 2 ca khám/);
  assert.equal(trend.emptyTitle, "Chưa có ca khám nào trong 8 tháng gần đây");
});
