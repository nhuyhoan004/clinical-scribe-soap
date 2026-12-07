/* components/screens/chips.tsx — nhãn trạng thái dùng lại ở nhiều màn hình. */

import { Chip } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { AUDIT_ACTIONS, ENCOUNTER_STATUS, TRANSCRIPT_STATUS, WORKFLOW_STATUS } from "@/lib/constants";

export function StatusChip({ status }: { status?: string }) {
  const meta = ENCOUNTER_STATUS[status ?? ""] || { label: status || "—", tone: "" };
  return <Chip label={meta.label} tone={meta.tone} />;
}

export function TranscriptChip({ status }: { status?: string }) {
  const meta = TRANSCRIPT_STATUS[status ?? ""] || { label: status || "—", tone: "" };
  return <Chip label={meta.label} tone={meta.tone} />;
}

export function WorkflowChip({ status }: { status?: string }) {
  const meta = WORKFLOW_STATUS[status ?? ""] || { label: status || "—", tone: "" };
  return <Chip label={meta.label} tone={meta.tone} />;
}

export function AuditChip({ action }: { action: string }) {
  const text = String(action);
  const tone =
    text.includes("failed") || text.includes("locked") || text.includes("reuse")
      ? "danger"
      : text.includes("succeeded")
        ? "ok"
        : "";
  const known = AUDIT_ACTIONS.find((item) => item.value === action);
  return <Chip label={known ? known.label : action} tone={tone} />;
}

/** Ca khám đang chạy workflow sinh bản nháp SOAP (BL-016) — hiện ở danh sách
 *  /encounters kể cả khi bác sĩ đã rời khỏi bàn làm việc của ca đó, vì việc
 *  sinh vẫn chạy ngầm trên máy chủ chứ không dừng theo trang đang mở. */
export function GeneratingChip() {
  return (
    <Chip
      label={
        <>
          <Icon name="spinner" size={11} className="animate-spin" />
          <span>Đang sinh SOAP</span>
        </>
      }
      tone="info"
    />
  );
}

/** Audio đã được lưu; worker STT vẫn đang tạo transcript ở nền. */
export function TranscribingChip() {
  return (
    <Chip
      label={
        <>
          <Icon name="spinner" size={11} className="animate-spin" />
          <span>Đang phiên âm</span>
        </>
      }
      tone="info"
    />
  );
}

/** Nhãn "đã tồn bao lâu" của ca khám còn mở. Quá 2 ngày thì tô đỏ: đủ lâu để coi
 *  là tồn đọng, không phải ca hôm nay. */
export function StaleChip({ days }: { days: number }) {
  return (
    <Chip
      label={days <= 0 ? "Hôm nay" : `${days} ngày`}
      tone={days >= 2 ? "danger" : days >= 1 ? "warn" : "ok"}
    />
  );
}
