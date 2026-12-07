/* components/dialogs/DeleteEncounterDialog.tsx — Hộp thoại xác nhận xoá ca khám.
 * ============================================================================
 *
 * Xoá ca khám tạo nhầm — chặn ở server nếu đã có note ký duyệt.
 * Thay thế popup window.confirm đơn sơ bằng hộp thoại lâm sàng rõ ràng,
 * cảnh báo chi tiết thông tin ca khám và hậu quả trước khi thực hiện.
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Modal } from "@/components/ui/overlay";
import { Banner } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { DefList, DefRow } from "@/components/ui/lists";
import { closeLayers, toast } from "@/lib/overlay";
import { useAppState } from "@/providers/AppStateProvider";
import { patientLabel, patientSubLabel } from "@/lib/people";
import { formatDateTime, shortId } from "@/lib/format";

export function DeleteEncounterDialog() {
  const router = useRouter();
  const { workspace, deleteEncounter } = useAppState();
  const [busy, setBusy] = useState(false);

  const encounter = workspace?.encounter;

  async function handleConfirm() {
    setBusy(true);
    try {
      const error = await deleteEncounter();
      if (error) {
        toast(error);
        setBusy(false);
        return;
      }
      closeLayers();
      toast("Đã xoá ca khám.");
      router.push("/encounters");
    } catch (err) {
      toast(`Lỗi khi gọi API: ${(err as Error).message}`);
      setBusy(false);
    }
  }

  return (
    <Modal
      title="Xoá ca khám"
      body={
        <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
          <Banner
            title="Lưu ý quan trọng:"
            text="Chỉ xoá được nếu ca khám chưa có ghi chú ký duyệt. Thao tác này không thể hoàn tác và ca khám sẽ được gỡ vĩnh viễn khỏi danh sách làm việc."
            tone="danger"
          />

          <div style={{ marginTop: "4px" }}>
            <DefList>
              <DefRow
                label="Bệnh nhân"
                value={encounter ? patientLabel(encounter) : `Ca khám ${workspace?.id ? shortId(workspace.id) : "—"}`}
              />
              {encounter ? <DefRow label="Thông tin" value={patientSubLabel(encounter) || "—"} /> : null}
              <DefRow
                label="Thời gian khám"
                value={encounter ? formatDateTime(encounter.occurred_at) : "—"}
              />
              <DefRow
                label="Loại ca khám"
                value={encounter?.encounter_type || "Khám bệnh"}
              />
              <DefRow
                label="Mã ca khám"
                value={workspace?.id ? shortId(workspace.id) : "—"}
              />
            </DefList>
          </div>
        </div>
      }
      foot={
        <>
          <Btn label="Huỷ bỏ" size="sm" onClick={closeLayers} disabled={busy} />
          <Btn
            label={busy ? "Đang xoá…" : "Xác nhận xoá ca khám"}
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
