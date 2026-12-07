/* components/screens/workspace/TranscriptPanel.tsx — tab Bản ghi.
 * ============================================================================
 *
 * Danh sách và nội dung đều là dữ liệu THẬT
 * (`GET /encounters/{id}/transcripts`, `GET /transcripts/{id}`). Ca khám chưa có
 * bản ghi thì mời dán vào — cũng là luồng thật (POST .../transcripts).
 */

"use client";

import { useRef, useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { Icon } from "@/components/ui/Icon";
import { Banner, EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { TranscriptChip } from "@/components/screens/chips";
import { AddTranscript } from "./AddTranscript";
import { formatBytes, formatDateTime, shortId } from "@/lib/format";
import { sttFailureMessage } from "@/lib/upload";
import { parseTranscript, type TurnData } from "@/lib/speakers";
import { useAuth } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";
import { toast } from "@/lib/overlay";
import { ApprovedNoteSeal } from "./ApprovedNoteSeal";
import * as api from "@/lib/api";
import type { RecordingTranscriptionResult, TranscriptUtterance } from "@/lib/types";

export function TranscriptPanel({ pendingRecordingId = null }: { pendingRecordingId?: string | null }) {
  const router = useRouter();
  const { isAdmin } = useAuth();
  const { workspace, reloadTranscripts, selectTranscript, note } = useAppState();
  const [showAdd, setShowAdd] = useState(false);
  const [pendingResult, setPendingResult] = useState<RecordingTranscriptionResult | null>(null);
  const [pendingError, setPendingError] = useState<string | null>(null);
  const [pollAttempt, setPollAttempt] = useState(0);
  const isApproved = note?.status === "approved";

  const list = workspace?.transcripts || [];
  const selectedId = workspace?.selectedTranscriptId ?? null;
  const selectedItem = list.find((item) => item.id === selectedId);
  const uploadedFromFile = list.some((item) => item.id === selectedId && item.source === "upload");
  const emptyRefreshEncounterRef = useRef<string | null>(null);

  // Có thể bác sĩ mở ca từ danh sách thay vì toast theo dõi recording, hoặc STT
  // hoàn tất khi tab Bản ghi đang unmount. Khi tab rỗng được mở, hỏi máy chủ lại
  // đúng một lần cho mỗi lần mount/ca thay vì tin tuyệt đối vào cache workspace.
  useEffect(() => {
    const encounterId = workspace?.id;
    if (!encounterId || isAdmin || pendingRecordingId || list.length) return;
    if (emptyRefreshEncounterRef.current === encounterId) return;
    emptyRefreshEncounterRef.current = encounterId;
    void reloadTranscripts(encounterId);
  }, [workspace?.id, isAdmin, pendingRecordingId, list.length, reloadTranscripts]);

  // POST /recordings chỉ xác nhận đã lưu audio và xếp job (202), chưa thể có
  // transcript ngay. Theo dõi đúng recording được truyền từ hộp thoại tạo ca;
  // nếu không có bước này, màn hình sẽ gọi nhầm trạng thái "chưa có bản ghi".
  useEffect(() => {
    const encounterId = workspace?.id;
    if (!pendingRecordingId || !encounterId || isAdmin) return;

    let active = true;
    let timer: number | undefined;
    setPendingResult(null);
    setPendingError(null);

    async function poll() {
      try {
        const response = await api.recordingTranscription(pendingRecordingId as string);
        if (!response.ok) {
          throw new Error(await api.errorDetail(response, "Không đọc được tiến trình phiên âm"));
        }
        const current: RecordingTranscriptionResult = await response.json();
        if (!active) return;
        setPendingResult(current);

        if (current.status === "succeeded") {
          // Chỉ nạp phần transcript vừa hoàn tất. `loadWorkspace(..., true)` có
          // chủ ý reset tab về Tóm tắt; gọi nó từ chính tab Bản ghi sẽ unmount
          // component này và tạo vòng lặp "bấm Bản ghi -> bị đẩy ra".
          await reloadTranscripts(encounterId as string);
          if (!active) return;
          router.replace(`/encounters/${encodeURIComponent(encounterId as string)}?tab=transcript`, { scroll: false });
          return;
        }
        if (current.status === "failed") return;
        timer = window.setTimeout(() => void poll(), 1_500);
      } catch (error) {
        if (active) setPendingError((error as Error).message);
      }
    }

    void poll();
    return () => {
      active = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [pendingRecordingId, workspace?.id, isAdmin, reloadTranscripts, router, pollAttempt]);

  // Mặc định mở bản ghi mới nhất.
  useEffect(() => {
    if (isAdmin) return;
    if (list.length && !selectedId) selectTranscript(list[0].id);
  }, [isAdmin, list, selectedId, selectTranscript]);

  if (isAdmin) {
    return (
      <EmptyState
        title="Quản trị viên không đọc được bản ghi"
        text="Chỉ bác sĩ phụ trách ca khám mới có quyền xem nội dung transcript."
        iconName="shield"
      />
    );
  }

  if (!workspace) return null;

  if (workspace.transcriptsError) {
    return (
      <ErrorState
        message={workspace.transcriptsError}
        onRetry={() => void reloadTranscripts(workspace.id)}
      />
    );
  }

  // Không có bản ghi thật -> mời dán vào, đây là luồng THẬT
  // (POST /encounters/{id}/transcripts), không phải nguyên mẫu.
  if (!list.length) {
    const jobFailed = pendingResult?.status === "failed";
    if (pendingRecordingId && !jobFailed && !pendingError) {
      const processingText =
        pendingResult?.status === "processing"
          ? "Đang phiên âm, tách người nói và căn timestamp theo từng câu…"
          : pendingResult?.status === "succeeded"
            ? "Phiên âm đã hoàn tất. Đang nạp nội dung hội thoại…"
            : "Audio đã được lưu an toàn. Đang chờ worker STT bắt đầu xử lý…";
      return (
        <div className="card__body">
          <EmptyState
            title="Audio đã được máy chủ nhận"
            text="Bạn không cần tải lại tệp. Bản ghi sẽ tự xuất hiện tại đây khi pipeline STT hoàn tất."
            compact
            iconName="mic"
            dense
          />
          <div style={{ marginTop: "16px" }}>
            <Banner text={processingText} tone="info" spin />
          </div>
          <Skeleton lines={4} />
        </div>
      );
    }

    if (pendingRecordingId && (jobFailed || pendingError)) {
      const failure = jobFailed ? sttFailureMessage(pendingResult.error_code) : pendingError || "Không đọc được tiến trình STT.";
      return (
        <div className="card__body">
          <ErrorState message={failure} onRetry={() => setPollAttempt((value) => value + 1)} />
          {!isApproved ? (
            <div style={{ marginTop: "16px" }}>
              <AddTranscript encounterId={workspace.id} />
            </div>
          ) : null}
        </div>
      );
    }

    return (
      <div className="card__body">
        {isApproved ? <ApprovedNoteSeal /> : null}
        <EmptyState
          title="Ca khám chưa có bản ghi"
          text="Ghi âm buổi khám, tải tệp bản ghi có sẵn, hoặc dán nội dung. Máy chủ sẽ tự chuẩn hoá nhãn người nói và chữ viết tắt."
          compact
          iconName="transcript"
          dense
        />
        {!isApproved ? (
          <div style={{ marginTop: "16px" }}>
            <AddTranscript encounterId={workspace.id} />
          </div>
        ) : null}
      </div>
    );
  }

  function copyTranscriptContent() {
    const content = workspace?.transcriptDetail?.content;
    if (!content) {
      toast.warn("Chưa có nội dung để sao chép.");
      return;
    }
    void navigator.clipboard?.writeText(content);
    toast.success("Đã sao chép nội dung hội thoại vào bộ nhớ tạm.");
  }

  return (
    <div className="card__body">
      {isApproved ? <ApprovedNoteSeal /> : null}

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "14px", flexWrap: "wrap", gap: "8px" }}>
        <div className="card__title">Bản ghi hội thoại ({list.length})</div>
        <div style={{ display: "flex", gap: "8px" }}>
          {workspace?.transcriptDetail?.content ? (
            <Btn label="Sao chép nội dung" size="sm" icon="copy" onClick={copyTranscriptContent} />
          ) : null}
          {isApproved ? null : (
            <Btn
              label={showAdd ? "Đóng thêm mới" : "Thêm bản ghi mới"}
              icon={showAdd ? "x" : "plus"}
              size="sm"
              onClick={() => setShowAdd((prev) => !prev)}
            />
          )}
        </div>
      </div>

      {showAdd ? (
        <div style={{ marginBottom: "18px", padding: "16px", background: "var(--panel)", borderRadius: "var(--r-card)" }}>
          <AddTranscript encounterId={workspace.id} />
        </div>
      ) : null}

      <div style={{ marginBottom: "18px" }}>
        {list.map((transcript) => (
          <button
            key={transcript.id}
            className={`transcriptpick${transcript.id === selectedId ? " is-active" : ""}`}
            type="button"
            onClick={() => selectTranscript(transcript.id)}
          >
            <Icon name="transcript" size={15} />
            <div style={{ minWidth: 0, textAlign: "left" }}>
              <div className="personrow__name">{`Bản ghi ${shortId(transcript.id)}`}</div>
              <div className="personrow__sub">
                {`${transcript.character_count ?? 0} ký tự · ${formatDateTime(transcript.created_at)}`}
              </div>
            </div>
            <span style={{ marginLeft: "auto" }}>
              <TranscriptChip status={transcript.processing_status} />
            </span>
          </button>
        ))}
      </div>

      <div className="card__title" style={{ marginBottom: "14px" }}>
        Nội dung hội thoại
      </div>

      {/* BL-012: nhắc cố định (không phải toast) rằng bản ghi này trích từ tệp và
          còn một bước rà soát nữa mới tới trợ lý. */}
      {uploadedFromFile ? (
        <div style={{ marginBottom: "14px" }}>
          <Banner
            text="Nội dung dưới đây được trích từ tệp bạn tải lên. Rà soát trước khi sang tab “Soạn ghi chú” để chạy trợ lý."
            tone="info"
            title="Chờ bác sĩ rà soát:"
          />
        </div>
      ) : null}

      <TranscriptBody />
    </div>
  );
}

/** Nội dung của bản ghi đang chọn — dữ liệu THẬT từ GET /transcripts/{id}. */
function TranscriptBody() {
  const { workspace, selectTranscript } = useAppState();
  if (!workspace) return null;

  if (workspace.transcriptDetailError) {
    return (
      <ErrorState
        message={workspace.transcriptDetailError}
        onRetry={() => {
          if (workspace.selectedTranscriptId) selectTranscript(workspace.selectedTranscriptId);
        }}
      />
    );
  }

  if (!workspace.transcriptDetail) return <Skeleton lines={5} />;

  const detail = workspace.transcriptDetail;
  const { turns } = parseTranscript(detail.content);

  return (
    <>
      {/* BL-012: transcript đến từ tệp tải lên. Tệp gốc vẫn được giữ trên máy chủ
          nên bác sĩ đối chiếu được; ở đây hiện tên tệp và dung lượng. */}
      {detail.upload ? (
        <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", marginBottom: "14px" }}>
          <Chip
            label={`Tệp gốc: ${detail.upload.original_filename} · ${formatBytes(detail.upload.size_bytes)}`}
            tone="info"
          />
        </div>
      ) : null}

      {detail.recording_id ? (
        <AudioLinkedTranscript recordingId={detail.recording_id} transcriptId={detail.id} fallbackTurns={turns} />
      ) : turns.length ? (
        <div className="turns">
          {turns.map((turn, index) => (
            <Turn key={index} turn={turn} />
          ))}
        </div>
      ) : (
        <EmptyState title="Bản ghi rỗng" text="Máy chủ trả về nội dung trống." compact />
      )}
    </>
  );
}

/** Final STT lưu timestamp theo câu; audio được fetch có Authorization rồi phát từ Blob URL. */
function AudioLinkedTranscript({
  recordingId,
  transcriptId,
  fallbackTurns,
}: {
  recordingId: string;
  transcriptId: string;
  fallbackTurns: TurnData[];
}) {
  const audioRef = useRef<HTMLAudioElement>(null);
  // Lượt đang sửa và chữ trong ô. Chỉ một lượt được mở mỗi lần: sửa nhiều dòng
  // cùng lúc thì mỗi dòng là một lần ghi, rất dễ mất phần chưa lưu.
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  async function saveEdit(utteranceId: string) {
    const text = draft.trim();
    if (!text || saving) return;
    setSaving(true);
    try {
      const response = await api.updateUtteranceText(transcriptId, utteranceId, text);
      if (!response.ok) {
        toast(await api.errorDetail(response, "Không lưu được nội dung"));
        return;
      }
      const saved: TranscriptUtterance = await response.json();
      setResult((current) =>
        current
          ? {
              ...current,
              utterances: current.utterances.map((item) =>
                item.utterance_id === utteranceId ? { ...item, text: saved.text } : item,
              ),
            }
          : current,
      );
      setEditingId(null);
    } catch (error) {
      toast(`Không gọi được API: ${(error as Error).message}`);
    } finally {
      setSaving(false);
    }
  }

  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [result, setResult] = useState<RecordingTranscriptionResult | null>(null);

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    void Promise.all([api.recordingTranscription(recordingId), api.recordingAudio(recordingId)])
      .then(async ([transcriptionResponse, audioResponse]) => {
        if (!transcriptionResponse.ok || !audioResponse.ok) return;
        const transcription: RecordingTranscriptionResult = await transcriptionResponse.json();
        const blob = await audioResponse.blob();
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setResult(transcription);
        setAudioUrl(objectUrl);
      })
      .catch(() => undefined);
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [recordingId]);

  function playAt(utterance: TranscriptUtterance) {
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = utterance.start_ms / 1000;
    void audio.play();
  }

  if (!result?.utterances.length || !audioUrl) {
    return fallbackTurns.length ? (
      <div className="turns">
        {fallbackTurns.map((turn, index) => <Turn key={index} turn={turn} />)}
      </div>
    ) : <Skeleton lines={5} />;
  }

  return (
    <>
      <audio ref={audioRef} src={audioUrl} controls preload="metadata" style={{ width: "100%", marginBottom: "14px" }} />
      <p className="card__sub" style={{ marginBottom: "10px" }}>
        Bấm một câu để phát audio từ đúng mốc thời gian.
      </p>
      <div className="turns">
        {result.utterances.map((utterance) => {
          const isDoctor = utterance.role === "doctor";
          const uncertain = utterance.attribution_status !== "attributed" || utterance.role === "unknown";
          const who = roleLabel(utterance.role);
          const editing = editingId === utterance.utterance_id;
          return (
            <div key={utterance.utterance_id} className={`turn turn--${isDoctor ? "doc" : "pat"}`}>
              <span className="turn__avatar" aria-hidden="true">{isDoctor ? "BS" : utterance.role === "patient" ? "BN" : "?"}</span>
              <div className="turn__bubble">
                <div className="turn__meta">
                  <span className="turn__who">{who}</span>
                  <span className="turn__time">{formatAudioTime(utterance.start_ms)}</span>
                  {uncertain ? <span className="turn__flag"><Icon name="alert" size={11} /><span>Cần đối chiếu</span></span> : null}
                  {!editing ? (
                    <button
                      type="button"
                      className="turn__edit"
                      title="Sửa nội dung dòng này"
                      aria-label={`Sửa nội dung lượt ${who} lúc ${formatAudioTime(utterance.start_ms)}`}
                      onClick={() => {
                        setEditingId(utterance.utterance_id);
                        setDraft(utterance.text);
                      }}
                    >
                      <Icon name="note" size={12} />
                    </button>
                  ) : null}
                </div>

                {editing ? (
                  <div className="turn__editor">
                    <textarea
                      className="turn__editor-input"
                      value={draft}
                      autoFocus
                      rows={2}
                      onChange={(event) => setDraft(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Escape") setEditingId(null);
                        // Enter lưu; Shift+Enter xuống dòng. Một lượt thoại là một
                        // dòng nên xuống dòng gần như không dùng tới.
                        if (event.key === "Enter" && !event.shiftKey) {
                          event.preventDefault();
                          void saveEdit(utterance.utterance_id);
                        }
                      }}
                    />
                    <div className="turn__editor-actions">
                      <Btn
                        label={saving ? "Đang lưu…" : "Lưu"}
                        size="sm"
                        variant="primary"
                        disabled={saving || !draft.trim()}
                        onClick={() => void saveEdit(utterance.utterance_id)}
                      />
                      <Btn label="Huỷ" size="sm" disabled={saving} onClick={() => setEditingId(null)} />
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    className="turn__play"
                    title="Bấm để phát audio từ đúng mốc thời gian"
                    onClick={() => playAt(utterance)}
                  >
                    <span className="turn__text">{uncertain ? <mark>{utterance.text}</mark> : utterance.text}</span>
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

function formatAudioTime(valueMs: number): string {
  const totalSeconds = Math.max(0, Math.floor(valueMs / 1000));
  return `${String(Math.floor(totalSeconds / 60)).padStart(2, "0")}:${String(totalSeconds % 60).padStart(2, "0")}`;
}

function roleLabel(role: TranscriptUtterance["role"]): string {
  return {
    doctor: "Bác sĩ",
    patient: "Bệnh nhân",
    caregiver: "Người chăm sóc",
    clinician_other: "Nhân viên y tế",
    other: "Người khác",
    unknown: "Chưa rõ",
  }[role];
}

/**
 * Một lượt thoại. Màu và chữ viết tắt đổi theo người nói để bác sĩ đọc lướt bắt
 * được nhịp hội thoại mà không cần đọc tên từng dòng.
 */
function Turn({ turn }: { turn: TurnData }) {
  const isDoctor = turn.who === "Bác sĩ";

  return (
    <div className={`turn turn--${isDoctor ? "doc" : "pat"}`}>
      <span className="turn__avatar" aria-hidden="true">
        {isDoctor ? "BS" : "BN"}
      </span>
      <div className="turn__bubble">
        <div className="turn__meta">
          <span className="turn__who">{turn.who}</span>
          <span className="turn__time">{turn.time}</span>
          {turn.low ? (
            <span className="turn__flag">
              <Icon name="alert" size={11} />
              <span>Cần xác nhận</span>
            </span>
          ) : null}
        </div>
        <div className="turn__text">{turn.low ? <mark>{turn.text}</mark> : <span>{turn.text}</span>}</div>
      </div>
    </div>
  );
}
