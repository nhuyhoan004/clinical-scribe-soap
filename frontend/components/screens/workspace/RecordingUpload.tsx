/* components/screens/workspace/RecordingUpload.tsx — ghi âm/tải ghi âm buổi khám (BL-013).
 * ============================================================================
 *
 * Hai cách lấy tệp audio, CÙNG một luồng xử lý sau đó: ghi âm trực tiếp bằng
 * micro (`useAudioRecorder` — MediaRecorder, không gửi âm thanh cho bên thứ ba)
 * hoặc chọn tệp đã có sẵn. Cả hai đều cho ra một `File`, đi qua đúng một đường:
 * xem tên/loại/dung lượng -> bấm tải lên -> máy chủ xếp một job STT bền vững,
 * frontend polling tới khi Gemini tạo transcript cuối có nhãn người nói.
 *
 * Khác `TranscriptUpload.tsx` (.txt/.md/.docx) ở hai chỗ: endpoint riêng
 * (`/recordings`, không phải `/transcripts/upload`) vì backend tách bảng
 * `recordings` khỏi `TranscriptUpload` (xem `src/services/recordings.py`), và
 * bước phiên âm có thể mất vài chục giây với ghi âm dài — thông báo chờ phải
 * nói rõ điều đó, không để bác sĩ tưởng trang bị treo.
 *
 * KHÔNG chạy trợ lý sau khi tải lên, giống hệt đường tải tệp văn bản.
 */

"use client";

import { useEffect, useRef, useState } from "react";
import { Banner } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { formatBytes } from "@/lib/format";
import { AUDIO_ACCEPT, audioKindLabel, sttFailureMessage, validateAudioFile } from "@/lib/upload";
import { useAudioRecorder } from "@/components/dialogs/useAudioRecorder";
import * as api from "@/lib/api";
import { toast } from "@/lib/overlay";
import type { RecordingTranscriptionResult, RecordingUploadResult } from "@/lib/types";

type Notice = { text: string; tone: "info" | "danger" | "warn" };

export function RecordingUpload({
  encounterId,
  onUploaded,
}: {
  encounterId: string;
  /** Gọi sau khi worker đã lưu final transcript. */
  onUploaded: (result: RecordingTranscriptionResult) => void | Promise<void>;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const activeRef = useRef(true);

  useEffect(() => () => {
    activeRef.current = false;
  }, []);

  function pick(selected: File | null) {
    setNotice(null);
    if (!selected) {
      setFile(null);
      return;
    }

    const problem = validateAudioFile(selected);
    if (problem) {
      setFile(null);
      setNotice({ text: problem, tone: "danger" });
      return;
    }

    setFile(selected);
  }

  // Ghi âm trực tiếp cho ra đúng một `File` — đưa thẳng qua `pick()` như khi
  // chọn tệp, để dùng chung phần xem trước/"Bỏ chọn"/"Tải lên và phiên âm" bên
  // dưới. Bác sĩ vẫn được xem lại trước khi tệp thật sự rời máy.
  const recorder = useAudioRecorder(pick, { encounterId });

  function reset() {
    setFile(null);
    setNotice(null);
    if (inputRef.current) inputRef.current.value = "";
  }

  async function submit() {
    if (!file) return;

    setBusy(true);
    setNotice({
      text: `Đang tải “${file.name}” lên và chuẩn hóa audio…`,
      tone: "info",
    });

    try {
      const response = await api.uploadRecording(encounterId, file);
      if (!response.ok) {
        setNotice({ text: await api.errorDetail(response, "Không phiên âm được tệp ghi âm"), tone: "danger" });
        setBusy(false);
        return;
      }

      const accepted: RecordingUploadResult = await response.json();
      setNotice({ text: "Audio đã được nhận. Đang phiên âm và tách người nói…", tone: "info" });

      let final: RecordingTranscriptionResult | null = null;
      while (activeRef.current) {
        const polled = await api.recordingTranscription(accepted.recording_id);
        if (!polled.ok) {
          setNotice({ text: await api.errorDetail(polled, "Không đọc được tiến trình STT"), tone: "danger" });
          break;
        }
        const current: RecordingTranscriptionResult = await polled.json();
        if (current.status === "succeeded") {
          final = current;
          break;
        }
        if (current.status === "failed") {
          setNotice({
            text: sttFailureMessage(current.error_code),
            tone: "danger",
          });
          break;
        }
        setNotice({
          text: current.status === "processing" ? "Đang phiên âm, tách người nói và căn timestamp…" : "Đang chờ worker STT…",
          tone: "info",
        });
        await new Promise((resolve) => window.setTimeout(resolve, 1_500));
      }

      if (final) {
        reset();
        toast.success(`Đã tạo bản ghi ${final.character_count} ký tự, có mốc audio theo từng câu.`);
        await onUploaded(final);
      }
    } catch (error) {
      setNotice({ text: `Không gọi được API: ${(error as Error).message}`, tone: "danger" });
    }

    setBusy(false);
  }

  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
        <span className="field__label">Ghi âm buổi khám</span>
        <span className="field__hint">.mp3, .wav, .m4a, .webm, .mp4, .ogg · tối đa 100 MB · Gemini diarization</span>
        <span style={{ marginLeft: "auto", display: "flex", gap: "8px" }}>
          {recorder.supported ? (
            <Btn
              label={
                recorder.preparing
                  ? "Đang mở micro…"
                  : recorder.finalizing
                    ? "Đang tạo tệp…"
                    : recorder.recording
                      ? "Dừng ghi"
                      : "Ghi âm trực tiếp"
              }
              icon={recorder.recording ? "stop" : "mic"}
              variant={recorder.recording ? "danger" : "primary"}
              size="sm"
              disabled={busy || recorder.preparing || recorder.finalizing}
              onClick={recorder.toggle}
            />
          ) : null}
          <Btn
            label="Chọn tệp có sẵn"
            icon="mic"
            size="sm"
            disabled={busy || recorder.preparing || recorder.recording || recorder.finalizing}
            onClick={() => inputRef.current?.click()}
          />
        </span>
      </div>

      {/* Giao diện Sóng âm động trực tiếp khi bác sĩ ghi âm */}
      {recorder.recording ? (
        <div className="waveform-box is-recording" style={{ marginTop: "14px" }}>
          <div className="waveform-bars">
            {Array.from({ length: 28 }).map((_, i) => (
              <span key={i} className="waveform-bar" />
            ))}
          </div>
          <div className="waveform-timer">
            <span className="rec-pulse-dot" />
            <span>
              {String(Math.floor(recorder.seconds / 60)).padStart(2, "0")}:
              {String(recorder.seconds % 60).padStart(2, "0")}
            </span>
          </div>
          <span style={{ fontSize: "12px", color: "#be123c", marginTop: "6px", fontWeight: 500 }}>
            {recorder.realtimeStatus === "streaming"
              ? "Đang ghi file và hiển thị phiên âm tạm thời bằng Gemini Live."
              : recorder.realtimeStatus === "reconnecting"
                ? "Gemini Live đang kết nối lại; file ghi âm vẫn được lưu an toàn."
                : "Đang ghi file; realtime chưa sẵn sàng nhưng bản phiên âm cuối vẫn hoạt động."}
          </span>
          {recorder.realtimeText ? (
            <div
              aria-live="polite"
              style={{ marginTop: "10px", width: "100%", whiteSpace: "pre-wrap", color: "var(--text)", lineHeight: 1.55 }}
            >
              {recorder.realtimeText}
            </div>
          ) : null}
        </div>
      ) : null}

      {recorder.status && !recorder.recording ? <span className="field__hint">{recorder.status}</span> : null}
      {recorder.error ? (
        <div style={{ marginTop: "8px" }}>
          <Banner text={recorder.error} tone="danger" />
        </div>
      ) : null}

      <input
        ref={inputRef}
        type="file"
        accept={AUDIO_ACCEPT}
        aria-label="Chọn tệp ghi âm"
        style={{ display: "none" }}
        onChange={(event) => pick(event.target.files?.[0] ?? null)}
      />

      {file ? (
        <div className="defrow" style={{ marginTop: "12px" }}>
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="defrow__v">{file.name}</div>
            <div className="card__sub">
              {`${audioKindLabel(file.name)} · ${formatBytes(file.size)}`}
            </div>
          </div>
          <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
            <Chip label="Chưa tải lên" tone="warn" />
            <Btn label="Bỏ chọn" size="sm" disabled={busy} onClick={reset} />
            <Btn
              label={busy ? "Đang phiên âm…" : "Tải lên và phiên âm"}
              variant="primary"
              size="sm"
              icon="mic"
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
