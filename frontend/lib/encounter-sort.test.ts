import assert from "node:assert/strict";
import test from "node:test";
import {
  nextEncounterSort,
  sortEncounters,
  type EncounterSort,
} from "./encounter-sort.ts";

type Fixture = {
  patient_id: string;
  patient_identifier: string | null;
  encounter_type: string | null;
  clinician_name: string | null;
  occurred_at: string;
  status: string;
};

function fixture(overrides: Partial<Fixture>): Fixture {
  return {
    patient_id: "patient-fallback",
    patient_identifier: "BN-1",
    encounter_type: "Khám mới",
    clinician_name: "BS. An",
    occurred_at: "2026-08-31T08:00:00",
    status: "open",
    ...overrides,
  };
}

test("cột mới dùng chiều phù hợp và lần bấm tiếp theo đảo chiều", () => {
  const current: EncounterSort = { key: "patient", direction: "asc" };

  assert.deepEqual(nextEncounterSort(current, "occurred_at"), {
    key: "occurred_at",
    direction: "desc",
  });
  assert.deepEqual(nextEncounterSort(current, "patient"), {
    key: "patient",
    direction: "desc",
  });
});

test("mã bệnh nhân được sắp xếp tự nhiên và không làm đổi mảng nguồn", () => {
  const source = [
    fixture({ patient_identifier: "BN-10" }),
    fixture({ patient_identifier: "BN-2" }),
    fixture({ patient_identifier: "BN-1" }),
  ];

  const sorted = sortEncounters(source, { key: "patient", direction: "asc" });

  assert.deepEqual(sorted.map((item) => item.patient_identifier), ["BN-1", "BN-2", "BN-10"]);
  assert.deepEqual(source.map((item) => item.patient_identifier), ["BN-10", "BN-2", "BN-1"]);
});

test("trạng thái ưu tiên ca đang mở trước ca đã đóng và đã huỷ", () => {
  const source = [fixture({ status: "cancelled" }), fixture({ status: "closed" }), fixture({ status: "open" })];
  const ascending = sortEncounters(
    source,
    { key: "status", direction: "asc" },
  );
  const descending = sortEncounters(source, { key: "status", direction: "desc" });

  assert.deepEqual(ascending.map((item) => item.status), ["open", "closed", "cancelled"]);
  assert.deepEqual(descending.map((item) => item.status), ["cancelled", "closed", "open"]);
});

test("thời điểm không hợp lệ luôn nằm cuối ở cả hai chiều", () => {
  const source = [
    fixture({ occurred_at: "không-phải-ngày" }),
    fixture({ occurred_at: "2026-08-30T08:00:00" }),
    fixture({ occurred_at: "2026-08-31T08:00:00" }),
  ];

  assert.deepEqual(
    sortEncounters(source, { key: "occurred_at", direction: "desc" }).map((item) => item.occurred_at),
    ["2026-08-31T08:00:00", "2026-08-30T08:00:00", "không-phải-ngày"],
  );
  assert.equal(
    sortEncounters(source, { key: "occurred_at", direction: "asc" }).at(-1)?.occurred_at,
    "không-phải-ngày",
  );
});
