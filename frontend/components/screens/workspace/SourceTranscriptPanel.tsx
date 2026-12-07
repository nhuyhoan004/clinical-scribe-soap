/* components/screens/workspace/SourceTranscriptPanel.tsx — panel transcript đối chiếu ở cột phải (BL-051).
 * ============================================================================
 *
 * Thay chỗ `CopilotCard` ở cột phải bàn làm việc khi bác sĩ bấm vào một câu
 * SOAP có neo dữ kiện nguồn (`NotePanel.tsx`, `soap__item--sourced`). `turns`
 * là danh sách lượt thoại CHUẨN từ backend (`GET /notes/{id}/source-map`) —
 * cùng cách chia lượt lúc trích xuất, không phải suy luận riêng của
 * `parseTranscript()` — nên lượt tô sáng luôn đúng lượt đã sinh ra câu đó.
 */

"use client";

import { useEffect, useRef, useState } from "react";
import { Card } from "@/components/ui/layout";
import { IconBtn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import * as api from "@/lib/api";
import { useAppState } from "@/providers/AppStateProvider";

export function SourceTranscriptPanel() {
  const { sourceEvidence, closeSourceEvidence } = useAppState();
  const firstMatchRef = useRef<HTMLDivElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const stopAtSecondsRef = useRef<number | null>(null);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [audioError, setAudioError] = useState(false);
  const [activeAudioTurn, setActiveAudioTurn] = useState<number | null>(null);

  useEffect(() => {
    firstMatchRef.current?.scrollIntoView({ block: "center", behavior: "smooth" });
    // Cuộn lại mỗi lần bác sĩ bấm một câu KHÁC — không chỉ lần mở panel đầu tiên.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceEvidence?.lineText, sourceEvidence?.matchedTurnIndices.join(",")]);

  useEffect(() => {
    const recordingId = sourceEvidence?.recordingId;
    if (!recordingId) {
      setAudioUrl(null);
      setAudioError(false);
      return;
    }

    let active = true;
    let objectUrl: string | null = null;
    setAudioUrl(null);
    setAudioError(false);
    void api.recordingAudio(recordingId)
      .then(async (response) => {
        if (!response.ok) throw new Error("audio_unavailable");
        const blob = await response.blob();
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setAudioUrl(objectUrl);
      })
      .catch(() => {
        if (active) setAudioError(true);
      });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [sourceEvidence?.recordingId]);

  if (!sourceEvidence) return null;
  const { sectionLabel, lineText, turns, matchedTurnIndices, recordingId, turnAudio } = sourceEvidence;
  const matchedSet = new Set(matchedTurnIndices);
  const firstMatch = Math.min(...matchedTurnIndices);
  const firstMatchedAudioTurn = matchedTurnIndices.find((turnIndex) => Boolean(turnAudio[turnIndex]));

  function playSourceTurn(turnIndex: number) {
    const audio = audioRef.current;
    const timing = turnAudio[turnIndex];
    if (!audio || !timing || !audioUrl) return;
    audio.currentTime = timing.start_ms / 1000;
    stopAtSecondsRef.current = timing.end_ms / 1000;
    setActiveAudioTurn(turnIndex);
    void audio.play();
  }

  function keepPlaybackInsideEvidence() {
    const audio = audioRef.current;
    const stopAt = stopAtSecondsRef.current;
    if (!audio || stopAt === null || audio.currentTime < stopAt) return;
    audio.pause();
    stopAtSecondsRef.current = null;
    setActiveAudioTurn(null);
  }

  return (
    <Card
      head={{
        icon: "transcript",
        title: "Đối chiếu nguồn",
        sub: `Từ mục ${sectionLabel}`,
        divided: true,
        tools: [<IconBtn key="close" name="x" label="Đóng đối chiếu nguồn" onClick={closeSourceEvidence} />],
      }}
      className="card--fill source-panel"
      body={
        <>
          <div className="source-claim">
            <span className="source-claim__label">Nội dung cần xác minh</span>
            <div className="source-claim__text">{lineText}</div>
          </div>

          {recordingId ? (
            <div className="source-audio">
              <div className="source-audio__head">
                <div className="source-audio__title">
                  <span className="source-audio__icon"><Icon name="mic" size={14} /></span>
                  <span>
                    <b>Audio gốc</b>
                    <small>Phát đúng đoạn đã tạo nên dữ kiện này</small>
                  </span>
                </div>
                <button
                  type="button"
                  className="source-audio__primary"
                  disabled={!audioUrl || firstMatchedAudioTurn === undefined}
                  onClick={() => firstMatchedAudioTurn !== undefined && playSourceTurn(firstMatchedAudioTurn)}
                >
                  <Icon name="play" size={12} />
                  <span>Phát nguồn</span>
                </button>
              </div>
              {audioUrl ? (
                <audio
                  ref={audioRef}
                  className="source-audio__player"
                  src={audioUrl}
                  controls
                  preload="metadata"
                  onTimeUpdate={keepPlaybackInsideEvidence}
                  onEnded={() => setActiveAudioTurn(null)}
                />
              ) : (
                <div className={`source-audio__status${audioError ? " is-error" : ""}`}>
                  {audioError ? "Không tải được audio gốc. Bản ghi chữ vẫn có thể đối chiếu." : "Đang tải audio gốc…"}
                </div>
              )}
            </div>
          ) : null}

          <div className="source-panel__hint">
            {matchedTurnIndices.length > 1
              ? "Dữ kiện này được tổng hợp từ nhiều lượt thoại. Các lượt nguồn được đánh dấu bên dưới."
              : "Lượt thoại đã tạo nên dữ kiện được đánh dấu bên dưới."}
          </div>

          <div className="turns source-turns">
            {turns.map((turn) => {
              const isMatch = matchedSet.has(turn.turn_index);
              const timing = turnAudio[turn.turn_index];
              return (
                <div
                  key={turn.turn_index}
                  ref={isMatch && turn.turn_index === firstMatch ? firstMatchRef : undefined}
                  className={`turn turn--${turn.speaker === "doctor" ? "doc" : "pat"}${isMatch ? " turn--matched" : " turn--dim"}`}
                >
                  <span className="turn__avatar" aria-hidden="true">
                    {turn.speaker === "doctor" ? "BS" : "BN"}
                  </span>
                  <div className="turn__bubble">
                    <div className="turn__meta">
                      <span className="turn__who">{turn.speaker === "doctor" ? "Bác sĩ" : "Bệnh nhân"}</span>
                      {timing && audioUrl ? (
                        <button
                          type="button"
                          className={`turn__audio${activeAudioTurn === turn.turn_index ? " is-playing" : ""}`}
                          aria-label={`Phát audio nguồn từ ${formatAudioTime(timing.start_ms)}`}
                          onClick={() => playSourceTurn(turn.turn_index)}
                        >
                          <Icon name="play" size={10} />
                          <span>{formatAudioTime(timing.start_ms)}</span>
                        </button>
                      ) : null}
                      {isMatch ? (
                        <span className="turn__flag">
                          <Icon name="transcript" size={11} />
                          <span>Nguồn</span>
                        </span>
                      ) : null}
                    </div>
                    <div className="turn__text">{turn.text}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      }
    />
  );
}

function formatAudioTime(valueMs: number): string {
  const seconds = Math.max(0, Math.floor(valueMs / 1000));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}
