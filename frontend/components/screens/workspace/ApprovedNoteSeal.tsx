/* components/screens/workspace/ApprovedNoteSeal.tsx — con dấu thông báo đã ký duyệt.
 * ============================================================================
 *
 * Hiển thị thống nhất trên tất cả các tab trong bàn làm việc (Tóm tắt, Bản ghi,
 * Soạn ghi chú, Mã ICD, Lịch sử phiên bản) khi ghi chú lâm sàng đã được bác sĩ
 * ký duyệt. Tích hợp sẵn nút Sao chép SOAP và Xuất PDF trên mọi tab.
 */

"use client";

import { useState } from "react";
import { Icon } from "@/components/ui/Icon";
import { Btn } from "@/components/ui/primitives";
import { toast } from "@/lib/overlay";
import { patientLabel } from "@/lib/people";
import { useAppState } from "@/providers/AppStateProvider";
import * as api from "@/lib/api";

type Props = {
  style?: React.CSSProperties;
  className?: string;
};

export function ApprovedNoteSeal({ style, className }: Props) {
  const { note, workspace, soapText } = useAppState();
  const [pdfBusy, setPdfBusy] = useState(false);

  // Chỉ hiển thị khi ghi chú đã được ký duyệt chính thức
  if (!note || note.status !== "approved") {
    return null;
  }

  const encounter = workspace?.encounter;
  const hasContent = Boolean(
    soapText.S.trim() || soapText.O.trim() || soapText.A.trim() || soapText.P.trim(),
  );

  function copyAllSoap() {
    const textToCopy = `BỆNH ÁN LÂM SÀNG (SOAP)
Bệnh nhân: ${encounter ? patientLabel(encounter) : "N/A"}
Mã ca khám: ${encounter?.id || "N/A"}
Thời điểm: ${new Date().toLocaleString("vi-VN")}
----------------------------------------
[S] CHỦ QUAN (Subjective):
${soapText.S.trim() || "(Chưa ghi nhận)"}

[O] KHÁCH QUAN (Objective):
${soapText.O.trim() || "(Chưa ghi nhận)"}

[A] ĐÁNH GIÁ (Assessment):
${soapText.A.trim() || "(Chưa ghi nhận)"}

[P] KẾ HOẠCH (Plan):
${soapText.P.trim() || "(Chưa ghi nhận)"}
----------------------------------------`;

    void navigator.clipboard?.writeText(textToCopy);
    toast.success("Đã sao chép toàn bộ nội dung SOAP vào bộ nhớ tạm.", "Đã sao chép");
  }

  async function downloadPdf() {
    if (!note || note.status !== "approved" || pdfBusy) return;
    setPdfBusy(true);
    try {
      const response = await api.notePdf(note.id);
      if (!response.ok) {
        toast(await api.errorDetail(response, "Không xuất được PDF"));
        return;
      }

      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = `clinical-note-${note.id}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(objectUrl);
      toast.success("Đã tải PDF của ghi chú đã ký.", "Xuất PDF hoàn tất");
    } catch (error) {
      toast(`Không gọi được API xuất PDF: ${(error as Error).message}`);
    } finally {
      setPdfBusy(false);
    }
  }

  return (
    <div
      className={`soap-approved-seal${className ? ` ${className}` : ""}`}
      style={{ marginBottom: "14px", padding: "10px 14px", ...style }}
    >
      <span className="soap-approved-seal__icon">
        <Icon name="checkCircle" size={16} />
      </span>
      <div className="soap-approved-seal__info" style={{ flex: 1, minWidth: 0 }}>
        <div className="soap-approved-seal__title" style={{ fontSize: "13px" }}>
          Bản ghi lâm sàng chính thức — Đã ký duyệt
        </div>
        <div className="soap-approved-seal__sub" style={{ fontSize: "11.5px" }}>
          Ghi chú đã được khoá an toàn và lưu vào hồ sơ bệnh án. Không thể chỉnh sửa thêm.
        </div>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
        {hasContent ? (
          <Btn label="Sao chép SOAP" size="sm" icon="copy" onClick={copyAllSoap} />
        ) : null}
        <Btn
          label={pdfBusy ? "Đang tạo PDF…" : "Xuất PDF"}
          size="sm"
          icon={pdfBusy ? "spinner" : "download"}
          iconClassName={pdfBusy ? "animate-spin" : undefined}
          disabled={pdfBusy}
          onClick={() => void downloadPdf()}
        />
      </div>
    </div>
  );
}

