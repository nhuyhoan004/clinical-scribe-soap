/* components/screens/workspace/VersionsPanel.tsx — tab Lịch sử phiên bản.
 * ============================================================================
 *
 * Hồ sơ y tế không xoá: mỗi lần sửa nội dung (PATCH) hoặc ký duyệt để lại một
 * bản snapshot trong `note_versions`.
 *
 * Tích hợp Trình so sánh phiên bản trực quan (Visual Diff Viewer) để bác sĩ
 * xem rõ từng dòng dữ kiện thêm mới (+) hoặc xoá bỏ (-) giữa các lần sửa.
 */

"use client";

import { useEffect, useState } from "react";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import * as api from "@/lib/api";
import { formatDateTime, shortId } from "@/lib/format";
import { isSoapSubsectionTitle } from "@/lib/constants";
import { highlightClinical } from "@/lib/highlight";
import type { ApiError, NoteVersionItem } from "@/lib/types";
import { useAppState } from "@/providers/AppStateProvider";
import { ApprovedNoteSeal } from "./ApprovedNoteSeal";

type State = { rows: NoteVersionItem[] | null; loading: boolean; error: ApiError | null };

type DiffLine = { type: "same" | "add" | "del"; text: string };

function computeLineDiff(oldText: string, newText: string): DiffLine[] {
  const oldLines = (oldText || "").split("\n").map((l) => l.trim()).filter(Boolean);
  const newLines = (newText || "").split("\n").map((l) => l.trim()).filter(Boolean);

  const diff: DiffLine[] = [];
  const newSet = new Set(newLines);
  const oldSet = new Set(oldLines);

  for (const line of oldLines) {
    if (!newSet.has(line)) {
      diff.push({ type: "del", text: line });
    }
  }
  for (const line of newLines) {
    if (!oldSet.has(line)) {
      diff.push({ type: "add", text: line });
    } else {
      diff.push({ type: "same", text: line });
    }
  }
  return diff;
}

export function VersionsPanel() {
  const { note, soapText, icdSuggestions } = useAppState();
  const [state, setState] = useState<State>({ rows: null, loading: false, error: null });
  const [expandedVersion, setExpandedVersion] = useState<number | null>(null);
  const isApproved = note?.status === "approved";

  useEffect(() => {
    if (!note) {
      setState({ rows: null, loading: false, error: null });
      return;
    }
    let cancelled = false;
    setState({ rows: null, loading: true, error: null });
    (async () => {
      try {
        const response = await api.noteVersions(note.id);
        if (cancelled) return;
        if (!response.ok) {
          const message = await api.errorDetail(response, "Không tải được lịch sử phiên bản");
          setState({ rows: null, loading: false, error: { status: response.status, message } });
          return;
        }
        const rows: NoteVersionItem[] = await response.json();
        setState({ rows, loading: false, error: null });
        if (rows.length && expandedVersion === null) {
          setExpandedVersion(rows[0].version_number);
        }
      } catch (error) {
        if (cancelled) return;
        setState({
          rows: null,
          loading: false,
          error: { status: 0, message: `Không gọi được API: ${(error as Error).message}` },
        });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [note]);

  if (!note) {
    return (
      <div className="card__body">
        <EmptyState title="Chưa có note nào" text="Sinh bản nháp trước để có lịch sử phiên bản." iconName="history" />
      </div>
    );
  }

  if (state.loading) return <Skeleton lines={4} />;
  if (state.error) {
    return (
      <div className="card__body">
        <ErrorState message={state.error.message} status={state.error.status} />
      </div>
    );
  }
  if (!state.rows?.length) {
    return (
      <div className="card__body">
        {isApproved ? <ApprovedNoteSeal /> : null}
        <EmptyState
          title="Chưa có phiên bản nào"
          text="Mỗi lần sửa nội dung hoặc ký duyệt sẽ để lại một bản snapshot ở đây."
          iconName="history"
        />
      </div>
    );
  }

  const sections: { key: "subjective" | "objective" | "assessment" | "plan"; letter: string; label: string; current: string }[] = [
    { key: "subjective", letter: "S", label: "Chủ quan (Subjective)", current: soapText.S },
    { key: "objective", letter: "O", label: "Khách quan (Objective)", current: soapText.O },
    { key: "assessment", letter: "A", label: "Đánh giá (Assessment)", current: soapText.A },
    { key: "plan", letter: "P", label: "Kế hoạch (Plan)", current: soapText.P },
  ];

  return (
    <div className="card__body">
      {isApproved ? <ApprovedNoteSeal /> : null}
      <div style={{ marginBottom: "14px", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <div>
          <div className="card__title">Lịch sử thay đổi ({state.rows.length} phiên bản)</div>
          <p className="card__sub">Đối chiếu khác biệt giữa bản snapshot cũ và bản nháp hiện tại.</p>
        </div>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
        {state.rows.map((version) => {
          const isExpanded = expandedVersion === version.version_number;
          return (
            <div
              key={version.version_number}
              style={{
                border: "1px solid var(--hairline)",
                borderRadius: "var(--r-card)",
                overflow: "hidden",
                background: "var(--surface)",
              }}
            >
              {/* Header của phiên bản */}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  padding: "12px 14px",
                  background: isExpanded ? "var(--canvas)" : "var(--surface)",
                  cursor: "pointer",
                  userSelect: "none",
                }}
                onClick={() => setExpandedVersion((prev) => (prev === version.version_number ? null : version.version_number))}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                  <Icon name={isExpanded ? "dots" : "fwd"} size={14} />
                  <div>
                    <div style={{ fontSize: "13.5px", fontWeight: 700, color: "var(--ink)" }}>
                      {`Phiên bản ${version.version_number}`}
                    </div>
                    <div className="card__sub">
                      {`${formatDateTime(version.created_at)} · sửa bởi ${shortId(version.created_by_user_id)}`}
                    </div>
                  </div>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                  {version.change_reason ? <Chip label={version.change_reason} tone="info" /> : null}
                  <Chip
                    label={version.status === "approved" ? "Đã ký" : "Bản lưu"}
                    tone={version.status === "approved" ? "ok" : ""}
                  />
                </div>
              </div>

              {/* Chi tiết Visual Diff khi mở rộng */}
              {isExpanded ? (
                <div style={{ padding: "14px", borderTop: "1px solid var(--hairline)", background: "var(--surface)" }}>
                  <div style={{ fontSize: "12px", color: "var(--ink-soft)", marginBottom: "10px" }}>
                    So sánh Phiên bản {version.version_number} với Bản ghi chú hiện tại:
                  </div>

                  <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
                    {sections.map((sec) => {
                      const oldContent = version[sec.key] || "";
                      const diffLines = computeLineDiff(oldContent, sec.current);
                      const hasChanges = diffLines.some((l) => l.type !== "same");

                      return (
                        <div key={sec.key} className="diff-container">
                          <div className="diff-header">
                            <span>
                              [{sec.letter}] {sec.label}
                            </span>
                            {hasChanges ? (
                              <Chip label="Có thay đổi" tone="warn" />
                            ) : (
                              <span style={{ fontSize: "11px", color: "var(--ink-soft)", fontWeight: 400 }}>Không đổi</span>
                            )}
                          </div>
                          <div className="diff-body">
                            {diffLines.length ? (
                              diffLines.map((line, idx) => (
                                <div
                                  key={idx}
                                  className={`diff-line${
                                    line.type === "add"
                                      ? " diff-line--ins"
                                      : line.type === "del"
                                        ? " diff-line--del"
                                        : " diff-line--same"
                                  }`}
                                >
                                  <span className="diff-line__prefix">
                                    {line.type === "add" ? "+" : line.type === "del" ? "-" : " "}
                                  </span>
                                  <span>
                                    {isSoapSubsectionTitle(line.text) ? (
                                      <span className="soap__subheading" style={{ margin: "2px 0", display: "inline-block" }}>
                                        {line.text}
                                      </span>
                                    ) : (
                                      highlightClinical(line.text)
                                    )}
                                  </span>
                                </div>
                              ))
                            ) : (
                              <div style={{ padding: "8px 12px", color: "var(--ink-soft)", fontStyle: "italic" }}>
                                (Chưa ghi nhận nội dung)
                              </div>
                            )}
                          </div>
                        </div>
                      );
                    })}

                    {/* Mục Mã chẩn đoán ICD-10 */}
                    <div className="diff-container" style={{ marginTop: "4px" }}>
                      <div className="diff-header">
                        <span style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                          <Icon name="icd" size={13} />
                          <span>Mã ICD-10 của ca khám</span>
                        </span>
                        <span style={{ fontSize: "11px", color: "var(--ink-soft)" }}>
                          {icdSuggestions?.filter((i) => i.status === "accepted").length || 0} mã đã chấp nhận
                        </span>
                      </div>
                      <div className="diff-body" style={{ padding: "8px 12px" }}>
                        {icdSuggestions?.length ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                            {icdSuggestions.map((icd) => (
                              <div
                                key={icd.id}
                                style={{
                                  display: "flex",
                                  alignItems: "center",
                                  justifyContent: "space-between",
                                  padding: "4px 0",
                                  fontSize: "12.5px",
                                  borderBottom: "1px dashed var(--hairline)",
                                }}
                              >
                                <div>
                                  <strong style={{ color: "var(--primary)", marginRight: "8px" }}>{icd.code}</strong>
                                  <span>{icd.description}</span>
                                </div>
                                <Chip
                                  label={
                                    icd.status === "accepted"
                                      ? "Đã chấp nhận"
                                      : icd.status === "rejected"
                                        ? "Đã bỏ"
                                        : "Chờ duyệt"
                                  }
                                  tone={icd.status === "accepted" ? "ok" : icd.status === "rejected" ? "danger" : ""}
                                />
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div style={{ color: "var(--ink-soft)", fontStyle: "italic", fontSize: "12px" }}>
                            Chưa có mã ICD nào được gán cho ca khám này.
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}
