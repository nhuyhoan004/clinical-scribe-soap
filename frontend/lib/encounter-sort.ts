/* lib/encounter-sort.ts — quy tắc sắp xếp danh sách ca khám.
 * ============================================================================
 *
 * Tách khỏi component để cả bảng Tổng quan và trang Ca khám dùng đúng một quy
 * tắc. Giá trị thiếu luôn nằm cuối danh sách, kể cả khi đổi chiều sắp xếp.
 */

export type EncounterSortKey = "patient" | "type" | "clinician" | "occurred_at" | "status";
export type SortDirection = "asc" | "desc";

export type EncounterSort = {
  key: EncounterSortKey;
  direction: SortDirection;
};

type SortableEncounter = {
  patient_id: string;
  patient_identifier?: string | null;
  encounter_type?: string | null;
  clinician_name?: string | null;
  occurred_at: string;
  status: string;
};

const COLLATOR = new Intl.Collator("vi-VN", {
  numeric: true,
  sensitivity: "base",
});

const STATUS_ORDER: Record<string, number> = {
  open: 0,
  closed: 1,
  cancelled: 2,
};

/** Cột thời gian mặc định mới nhất trước; các cột chữ mặc định A → Z. */
export function nextEncounterSort(current: EncounterSort, key: EncounterSortKey): EncounterSort {
  if (current.key === key) {
    return { key, direction: current.direction === "asc" ? "desc" : "asc" };
  }
  return { key, direction: key === "occurred_at" ? "desc" : "asc" };
}

function isMissing(value: string | number | null | undefined): boolean {
  return value === null || value === undefined || value === "" || Number.isNaN(value);
}

function comparePresentLast<T extends string | number>(
  left: T | null | undefined,
  right: T | null | undefined,
  direction: SortDirection,
  compare: (a: T, b: T) => number,
): number {
  const leftMissing = isMissing(left);
  const rightMissing = isMissing(right);
  if (leftMissing || rightMissing) {
    if (leftMissing && rightMissing) return 0;
    return leftMissing ? 1 : -1;
  }
  return compare(left as T, right as T) * (direction === "asc" ? 1 : -1);
}

function text(value: string | null | undefined): string | null {
  const normalized = value?.trim();
  return normalized ? normalized : null;
}

function compareEncounter(
  left: SortableEncounter,
  right: SortableEncounter,
  sort: EncounterSort,
): number {
  if (sort.key === "patient") {
    return comparePresentLast(
      text(left.patient_identifier) || text(left.patient_id),
      text(right.patient_identifier) || text(right.patient_id),
      sort.direction,
      (a, b) => COLLATOR.compare(a, b),
    );
  }
  if (sort.key === "type") {
    return comparePresentLast(text(left.encounter_type), text(right.encounter_type), sort.direction, (a, b) =>
      COLLATOR.compare(a, b),
    );
  }
  if (sort.key === "clinician") {
    return comparePresentLast(text(left.clinician_name), text(right.clinician_name), sort.direction, (a, b) =>
      COLLATOR.compare(a, b),
    );
  }
  if (sort.key === "occurred_at") {
    const leftTime = new Date(left.occurred_at).getTime();
    const rightTime = new Date(right.occurred_at).getTime();
    return comparePresentLast(leftTime, rightTime, sort.direction, (a, b) => a - b);
  }

  const leftRank = STATUS_ORDER[left.status] ?? null;
  const rightRank = STATUS_ORDER[right.status] ?? null;
  const ranked = comparePresentLast(leftRank, rightRank, sort.direction, (a, b) => a - b);
  if (ranked !== 0 || leftRank === null || rightRank === null) return ranked;
  return COLLATOR.compare(left.status, right.status) * (sort.direction === "asc" ? 1 : -1);
}

/** Trả về mảng mới và giữ nguyên thứ tự ban đầu khi hai giá trị bằng nhau. */
export function sortEncounters<T extends SortableEncounter>(
  encounters: readonly T[],
  sort: EncounterSort,
): T[] {
  return encounters
    .map((encounter, index) => ({ encounter, index }))
    .sort((left, right) => compareEncounter(left.encounter, right.encounter, sort) || left.index - right.index)
    .map(({ encounter }) => encounter);
}
