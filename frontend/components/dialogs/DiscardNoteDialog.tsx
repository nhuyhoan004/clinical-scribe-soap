/* components/dialogs/DiscardNoteDialog.tsx — Xác nhận xoá bản nháp ghi chú. */

"use client";

import { useState } from "react";
import { Modal } from "@/components/ui/overlay";
import { Banner } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { closeLayers, toast } from "@/lib/overlay";
import { useAppState } from "@/providers/AppStateProvider";

export function DiscardNoteDialog() {
  const { discardNote } = useAppState();
  const [busy, setBusy] = useState(false);

  async function handleConfirm() {
    setBusy(true);
    try {
      await discardNote();
      closeLayers();
      toast.success("Đã xoá bản nháp ghi chú.");
    } catch (err) {
      toast.error(`Không thể xoá: ${(err as Error).message}`);
      setBusy(false);
    }
  }

  return (
    <Modal
      title="Xoá bản nháp ghi chú"
      body={
        <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
          <Banner
            title="Lưu ý:"
            text="Toàn bộ nội dung SOAP, danh sách checklist và các mã ICD gợi ý của bản nháp này sẽ bị xoá để bạn có thể sinh lại từ đầu."
            tone="warn"
          />
          <p style={{ fontSize: "13px", color: "var(--ink-muted)", lineHeight: "1.5" }}>
            Bạn có chắc chắn muốn huỷ bản nháp ghi chú này không?
          </p>
        </div>
      }
      foot={
        <>
          <Btn label="Giữ lại" size="sm" onClick={closeLayers} disabled={busy} />
          <Btn
            label={busy ? "Đang xoá…" : "Xác nhận xoá"}
            variant="danger"
            size="sm"
            icon="trash"
            disabled={busy}
            onClick={() => void handleConfirm()}
          />
        </>
      }
    />
  );
}
