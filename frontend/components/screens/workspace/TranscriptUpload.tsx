/* components/screens/workspace/TranscriptUpload.tsx — tải tệp transcript (BL-012).
 * ============================================================================
 *
 * Luồng: chọn tệp -> xem tên/loại/dung lượng -> bấm tải lên -> máy chủ trích chữ,
 * lưu transcript và giữ lại tệp gốc -> danh sách bản ghi nạp lại và nội dung hiện
 * ra để bác sĩ RÀ SOÁT.
 *
 * KHÔNG chạy trợ lý sau khi tải lên. Sinh SOAP vẫn là một cú bấm riêng ở tab
 * "Soạn ghi chú", đúng như khi dán tay.
 *
 * Kiểm tra ở đây chỉ để phản hồi nhanh; máy chủ mới là nơi quyết định (xem
 * src/services/transcript_uploads.py). Hai bên cố tình dùng cùng con số và cùng
 * câu chữ để bác sĩ không thấy hai thông điệp khác nhau cho cùng một lỗi.
 */

"use client";

import { useRef, useState } from "react";
import { Banner } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { formatBytes } from "@/lib/format";
import { ACCEPT, kindLabel, validateFile } from "@/lib/upload";
import * as api from "@/lib/api";
import { toast } from "@/lib/overlay";
import type { TranscriptUploadResult } from "@/lib/types";

type Notice = { text: string; tone: "info" | "danger" | "warn" };

export function TranscriptUpload({
  encounterId,
  onUploaded,
}: {
  encounterId: string;
  /** Gọi sau khi máy chủ đã lưu transcript, để panel nạp lại và hiện nội dung. */
  onUploaded: (result: TranscriptUploadResult) => void | Promise<void>;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);

  function pick(selected: File | null) {
    setNotice(null);
    if (!selected) {
      setFile(null);
      return;
    }

    const problem = validateFile(selected);
    if (problem) {
      setFile(null);
      setNotice({ text: problem, tone: "danger" });
      return;
    }

    setFile(selected);
  }

  function reset() {
    setFile(null);
    setNotice(null);
    // Xoá giá trị của input để chọn lại đúng tệp vừa bỏ vẫn kích hoạt onChange.
    if (inputRef.current) inputRef.current.value = "";
  }

  async function submit() {
    if (!file) return;

    setBusy(true);
    setNotice({ text: `Đang tải “${file.name}” lên và trích nội dung…`, tone: "info" });

    try {
      const response = await api.uploadTranscript(encounterId, file);
      if (!response.ok) {
        setNotice({ text: await api.errorDetail(response, "Không tải được tệp lên"), tone: "danger" });
        setBusy(false);
        return;
      }

      const result: TranscriptUploadResult = await response.json();
      reset();
      // Dùng toast chứ không phải Banner tại chỗ: nạp lại danh sách bản ghi làm
      // trạng thái rỗng biến mất, kéo theo cả component này bị unmount — một
      // Banner cục bộ sẽ mất cùng nó và bác sĩ không thấy xác nhận nào. Toast nằm
      // ở store ngoài React nên sống qua lần unmount đó.
      toast(
        `Đã trích ${result.character_count} ký tự từ “${result.upload.original_filename}” và lưu bản ghi. ` +
          "Tệp gốc được giữ lại để đối chiếu.",
      );
      await onUploaded(result);
    } catch (error) {
      setNotice({ text: `Không gọi được API: ${(error as Error).message}`, tone: "danger" });
    }

    setBusy(false);
  }

  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
        <span className="field__label">Hoặc tải tệp bản ghi có sẵn</span>
        <span className="field__hint">.txt, .md, .docx · tối đa 5 MB</span>
        <span style={{ marginLeft: "auto" }}>
        <Btn
          label="Chọn tệp"
          icon="transcript"
          size="sm"
          disabled={busy}
          onClick={() => inputRef.current?.click()}
        />
        </span>
      </div>

      {/* Input thật bị ẩn: nút phía trên dùng đúng style `.btn` của hệ thống, còn
          `<input type="file">` mặc định thì không thể tạo kiểu theo được. */}
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPT}
        aria-label="Chọn tệp bản ghi"
        style={{ display: "none" }}
        onChange={(event) => pick(event.target.files?.[0] ?? null)}
      />

      {file ? (
        <div className="defrow" style={{ marginTop: "12px" }}>
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="defrow__v">{file.name}</div>
            <div className="card__sub">
              {`${kindLabel(file.name)} · ${formatBytes(file.size)}`}
            </div>
          </div>
          <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
            <Chip label="Chưa tải lên" tone="warn" />
            <Btn label="Bỏ chọn" size="sm" disabled={busy} onClick={reset} />
            <Btn
              label={busy ? "Đang tải lên…" : "Tải lên và trích nội dung"}
              variant="primary"
              size="sm"
              icon="transcript"
              disabled={busy}
              onClick={() => void submit()}
            />
          </div>
        </div>
      ) : null}

      {notice ? (
        <div style={{ marginTop: "12px" }}>
          <Banner text={notice.text} tone={notice.tone} />
        </div>
      ) : null}
    </div>
  );
}
