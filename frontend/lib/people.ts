/* lib/people.ts — tên hiển thị của bệnh nhân và bác sĩ.
 *
 * Backend trả `patient_name` chỉ cho bác sĩ phụ trách (tên là PHI, admin không
 * được đọc — xem `EncounterResponse`), nên giao diện phải có đường lui: tên →
 * mã hồ sơ → UUID rút gọn. Trước đây màn hình hiện thẳng UUID, đọc không ra ai.
 */

import { shortId } from "./format";
import type { Encounter } from "./types";

export function patientLabel(encounter: Pick<Encounter, "patient_name" | "patient_identifier" | "patient_id">): string {
  return encounter.patient_name || encounter.patient_identifier || shortId(encounter.patient_id);
}

/** Dòng phụ: mã hồ sơ khi đã hiện tên ở dòng chính, để vẫn đối chiếu được. */
export function patientSubLabel(
  encounter: Pick<Encounter, "patient_name" | "patient_identifier" | "patient_id">,
): string {
  if (encounter.patient_name && encounter.patient_identifier) return encounter.patient_identifier;
  if (encounter.patient_name) return shortId(encounter.patient_id);
  return "";
}

export function clinicianLabel(encounter: Pick<Encounter, "clinician_name" | "clinician_id">): string {
  return encounter.clinician_name || shortId(encounter.clinician_id);
}
