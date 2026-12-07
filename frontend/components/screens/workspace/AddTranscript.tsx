/* components/screens/workspace/AddTranscript.tsx — thêm bản ghi cho ca khám.
 * ============================================================================
 *
 * Giao diện Segmented Bar hiện đại cho 3 cách nhập:
 * 1. Ghi âm buổi khám / Tải file audio
 * 2. Tải tệp văn bản (.txt / .docx / .md)
 * 3. Dán trực tiếp nội dung hội thoại
 */

"use client";

import { useState, type ReactNode } from "react";
import { Banner } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { RecordingUpload } from "./RecordingUpload";
import { TranscriptUpload } from "./TranscriptUpload";
import * as api from "@/lib/api";
import { toast } from "@/lib/overlay";
import { useAppState } from "@/providers/AppStateProvider";

type Mode = "audio" | "file" | "paste";

export function AddTranscript({ encounterId }: { encounterId: string }) {
  const { reloadTranscripts } = useAppState();
  const [mode, setMode] = useState<Mode>("audio");
  const [text, setText] = useState("");
  const [message, setMessage] = useState<ReactNode>(null);
  const [submitting, setSubmitting] = useState(false);

  async function save() {
    const raw = text.trim();
    if (!raw) {
      setMessage(<Banner text="Chưa có nội dung để lưu." tone="warn" />);
      return;
    }

    setSubmitting(true);
    setMessage(<Banner text="Đang gửi lên máy chủ…" tone="info" />);

    try {
      const response = await api.createTranscript(encounterId, raw);
      if (!response.ok) {
        setMessage(<Banner text={await api.errorDetail(response, "Không lưu được bản ghi")} tone="danger" />);
      } else {
        setText("");
        setMessage(null);
        toast.success(`Đã lưu bản ghi ${raw.length} ký tự.`, "Thành công");
        await reloadTranscripts(encounterId);
        return;
      }
    } catch (error) {
      setMessage(<Banner text={`Không gọi được API: ${(error as Error).message}`} tone="danger" />);
    }

    setSubmitting(false);
  }

  return (
    <div className="add-transcript-box">
      {/* Segmented Control Bar */}
      <div className="segmented-control" role="tablist" aria-label="Phương thức nhập bản ghi">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "audio"}
          className={`segmented-control__item${mode === "audio" ? " is-active" : ""}`}
          onClick={() => {
            setMode("audio");
            setMessage(null);
          }}
        >
          <Icon name="mic" size={14} />
          <span>Ghi âm & Audio</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "file"}
          className={`segmented-control__item${mode === "file" ? " is-active" : ""}`}
          onClick={() => {
            setMode("file");
            setMessage(null);
          }}
        >
          <Icon name="transcript" size={14} />
          <span>Tệp văn bản</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "paste"}
          className={`segmented-control__item${mode === "paste" ? " is-active" : ""}`}
          onClick={() => {
            setMode("paste");
            setMessage(null);
          }}
        >
          <Icon name="note" size={14} />
          <span>Dán trực tiếp</span>
        </button>
      </div>

      <div className="add-transcript-content" style={{ marginTop: "14px" }}>
        {mode === "audio" ? (
          <div className="field">
            <RecordingUpload encounterId={encounterId} onUploaded={() => reloadTranscripts(encounterId)} />
          </div>
        ) : mode === "file" ? (
          <div className="field">
            <TranscriptUpload encounterId={encounterId} onUploaded={() => reloadTranscripts(encounterId)} />
          </div>
        ) : (
          <div className="field">
            <textarea
              className="textarea"
              rows={6}
              placeholder="Dán nội dung hội thoại vào đây (VD: Bác sĩ: ... / Bệnh nhân: ...)…"
              aria-label="Nội dung hội thoại"
              value={text}
              onChange={(event) => setText(event.target.value)}
            />

            <span className="field__hint">
              {text.trim()
                ? `${text.length} ký tự — chưa lưu, bấm “Lưu bản ghi” để gửi lên máy chủ.`
                : "Hỗ trợ tự động phân tích nhãn “Bác sĩ:” / “Bệnh nhân:” để phân tách lượt thoại."}
            </span>

            {message ? <div style={{ marginTop: "10px" }}>{message}</div> : null}

            <div style={{ marginTop: "12px" }}>
              <Btn
                label="Lưu bản ghi"
                variant="primary"
                icon="transcript"
                disabled={submitting || !text.trim()}
                onClick={() => void save()}
              />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
