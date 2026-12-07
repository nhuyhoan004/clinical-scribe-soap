/* components/screens/workspace/NotePanel.tsx — tab Soạn ghi chú.
 * ============================================================================
 *
 * Luồng THẬT từ đầu đến cuối: POST /encounters/{id}/notes chạy workflow lâm sàng
 * (chuẩn hoá -> trích dữ kiện -> soạn SOAP -> tra ICD) rồi LƯU kết quả thành note
 * `draft`; PATCH /notes/{id} lưu phần bác sĩ sửa; POST /notes/{id}/sign ký duyệt.
 *
 * Tích hợp tính năng:
 * - 1-Click Copy toàn bộ SOAP và copy từng mục (S, O, A, P)
 * - Khung hiển thị "ĐÃ KÝ DUYỆT" với con dấu số chính thức khi hoàn tất
 * - Hộp thoại xác nhận xoá bản nháp chuyên nghiệp
 * - Phím tắt Ctrl+S lưu nhanh
 */

"use client";

import { useEffect, useState } from "react";
import { Banner, EmptyState } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { highlightClinical } from "@/lib/highlight";
import { SignOffDialog } from "@/components/dialogs/SignOffDialog";
import { DiscardNoteDialog } from "@/components/dialogs/DiscardNoteDialog";
import {
  isSoapSubsectionTitle,
  SOAP_BACKEND_KEYS,
  SOAP_LETTERS,
  type SoapKey,
} from "@/lib/constants";
import { openOverlay, toast } from "@/lib/overlay";
import { patientLabel } from "@/lib/people";
import { MISSING_FIELD_LABEL, reviewReasonText } from "@/lib/review";
import { useAppState } from "@/providers/AppStateProvider";
import * as api from "@/lib/api";
import type { NoteSourceMap } from "@/lib/types";
import { ApprovedNoteSeal } from "./ApprovedNoteSeal";

export function NotePanel() {
  const {
    workspace,
    soapText,
    note,
    noteBanner,
    noteBusy,
    noteError,
    noteDirty,
    generateNote,
    saveNote,
  } = useAppState();

  const [sourceMap, setSourceMap] = useState<NoteSourceMap | null>(null);
  const [pdfBusy, setPdfBusy] = useState(false);

  // BL-051: bản đồ câu SOAP -> lượt thoại nguồn, đổi theo note đang mở. Nạp lại
  // mỗi khi note đổi (kể cả "Sinh lại từ bản ghi" tạo note mới cùng encounter).
  useEffect(() => {
    let cancelled = false;
    if (!note?.id) {
      setSourceMap(null);
      return;
    }
    (async () => {
      try {
        const response = await api.noteSourceMap(note.id);
        if (cancelled) return;
        setSourceMap(response.ok ? await response.json() : null);
      } catch {
        if (!cancelled) setSourceMap(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [note?.id]);

  if (!workspace) return null;

  const encounter = workspace.encounter;
  const isApproved = note?.status === "approved";
  const hasContent = Object.values(soapText).some((value) => value.trim().length > 0);

  function copyAllSoap() {
    if (!hasContent) {
      toast.warn("Chưa có nội dung SOAP để sao chép.");
      return;
    }
    const patientName = encounter ? patientLabel(encounter) : "Bệnh nhân";
    const textToCopy = `BỆNH ÁN SOAP — ${patientName}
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
    <div className="card__body">
      {/* Khi đã ký duyệt: Một thanh duy nhất tinh gọn tích hợp nút sao chép và xuất PDF */}
      {isApproved ? (
        <ApprovedNoteSeal />
      ) : (
        /* Khi đang soạn nháp */
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "8px",
            marginBottom: "10px",
            flexWrap: "wrap",
          }}
        >
          <div className="card__title" style={{ fontSize: "14px" }}>Bản nháp ghi chú</div>

          {note ? (
            <Chip
              label={noteBanner?.label ?? "Bản nháp — đã lưu"}
              tone={noteBanner ? (noteBanner.state === "approved" ? "ok" : "warn") : "info"}
            />
          ) : null}

          {noteDirty ? <Chip label="Có sửa chưa lưu (Ctrl+S)" tone="warn" /> : null}

          <div style={{ marginLeft: "auto", display: "flex", gap: "8px", flexWrap: "wrap" }}>
            {hasContent ? (
              <Btn
                label="Sao chép SOAP"
                size="sm"
                icon="copy"
                onClick={copyAllSoap}
              />
            ) : null}

            <Btn
              label={noteBusy ? "Đang sinh…" : note ? "Sinh lại từ bản ghi" : "Sinh bản nháp từ bản ghi"}
              variant={note ? "" : "primary"}
              size="sm"
              icon={noteBusy ? "spinner" : "copilot"}
              iconClassName={noteBusy ? "animate-spin" : undefined}
              disabled={noteBusy}
              onClick={() => void generateNote(Boolean(note))}
            />
          </div>
        </div>
      )}

      {noteBusy ? (
        <div style={{ marginBottom: "14px" }}>
          <Banner
            text="Đang chạy workflow: chuẩn hoá bản ghi, trích dữ kiện, soạn SOAP, tra mã ICD. Việc này có thể mất vài chục giây."
            tone="info"
            spin
          />
        </div>
      ) : null}

      {noteError ? <Banner text={noteError} tone="danger" title="Trợ lý chưa dựng được note:" /> : null}

      {note && !isApproved ? (
        <div style={{ marginBottom: "14px" }}>
          <Banner
            text={
              noteBanner?.detail ??
              "Nội dung dưới đây do trợ lý soạn từ bản ghi, mỗi câu có neo dữ kiện nguồn. Bác sĩ phải đọc lại và xác nhận trước khi ký."
            }
            tone={noteBanner?.severity === "warning" ? "warn" : "info"}
            title={noteBanner?.headline ?? "Bản nháp AI:"}
          />
        </div>
      ) : null}

      {!note && !noteBusy && !hasContent ? (
        <EmptyState
          title="Chưa có bản nháp"
          text="Bấm “Sinh bản nháp từ bản ghi” để trợ lý đọc bản ghi và soạn SOAP có neo dữ kiện nguồn. Kết quả được lưu ngay trên máy chủ; bác sĩ sửa lại rồi bấm “Lưu bản nháp”."
          iconName="note"
          compact
        />
      ) : null}

      {/* Bốn khối SOAP */}
      <div className={`soap${isApproved ? " soap--locked" : ""}`}>
        {(Object.keys(SOAP_LETTERS) as SoapKey[]).map((key) => (
          <SoapSection
            key={key}
            soapKey={key}
            label={SOAP_LETTERS[key]}
            isApproved={isApproved}
            sourceMap={sourceMap}
          />
        ))}
      </div>

      {/* Thanh hành động chân trang */}
      <div style={{ display: "flex", gap: "8px", marginTop: "20px", alignItems: "center" }}>
        {!isApproved ? (
          <>
            <Btn
              label={noteDirty ? "Lưu bản nháp (Ctrl+S)" : "Lưu bản nháp"}
              icon="note"
              variant={noteDirty ? "primary" : ""}
              disabled={!note || noteBusy}
              onClick={() => {
                void saveNote();
                toast.success("Đã lưu bản nháp ghi chú.");
              }}
            />
            <Btn
              label="Ký và hoàn tất"
              variant={noteDirty ? "" : "primary"}
              icon="sign"
              onClick={() => openOverlay(<SignOffDialog />)}
            />
            {note ? (
              <span style={{ marginLeft: "auto" }}>
                <Btn
                  label="Xoá bản nháp"
                  icon="trash"
                  disabled={noteBusy}
                  onClick={() => openOverlay(<DiscardNoteDialog />)}
                />
              </span>
            ) : null}
          </>
        ) : (
          <div style={{ display: "flex", alignItems: "center", gap: "8px", width: "100%" }}>
            <span style={{ fontSize: "12.5px", color: "var(--ink-soft)" }}>
              Ca khám đã hoàn tất hồ sơ SOAP chính thức.
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * Một mục SOAP. Mặc định ở chế độ ĐỌC: chữ thường, con số/phủ định được highlight tinh tế.
 */
function SoapSection({
  soapKey,
  label,
  isApproved,
  sourceMap,
}: {
  soapKey: SoapKey;
  label: string;
  isApproved: boolean;
  sourceMap: NoteSourceMap | null;
}) {
  const { soapText, setSoapBlock, note, openSourceEvidence, checklist, acknowledgeMissingField } = useAppState();
  const [editing, setEditing] = useState(false);

  const text = soapText[soapKey];
  const section = note?.sections.find((item) => item.key === SOAP_BACKEND_KEYS[soapKey]);
  const isUnrecorded = Boolean(section && !section.is_recorded && text.trim() === (section.content || "").trim());

  const backendKey = SOAP_BACKEND_KEYS[soapKey];
  const sourceItems = sourceMap?.available ? sourceMap.sections[backendKey] : undefined;

  // Chỉ profile `minimal` giữ dữ kiện cần rà soát lại trong bản nháp, nên chỉ ở
  // đó mới có gì để đánh dấu. Profile của note lấy từ chính snapshot sinh ra nó,
  // không lấy từ cấu hình hiện tại của máy chủ.
  const isMinimalProfile = sourceMap?.available && sourceMap.review_profile === "minimal";
  const factReview = isMinimalProfile ? sourceMap.fact_review : undefined;

  // Câu hỏi bổ sung cho đúng mục này (chỉ Assessment và Plan có quy tắc).
  const missingItem = isMinimalProfile
    ? (checklist?.items || []).find((item) => item.field === backendKey && !item.is_acknowledged)
    : undefined;

  const match = label.match(/^(.*?)(?:\s*\((.*?)\))?$/);
  const mainLabel = match?.[1] || label;
  const subLabel = match?.[2] || "";

  // Đếm số câu có neo nguồn
  const sourcedCount = sourceItems
    ? Object.values(sourceItems).filter((item) => {
        const factIds = item?.fact_ids || [];
        return factIds.some((id) => (sourceMap?.evidence[id]?.length ?? 0) > 0);
      }).length
    : 0;

  const reviewCount = sourceItems
    ? Object.values(sourceItems).filter((item) => (item?.fact_ids || []).some((id) => factReview?.[id])).length
    : 0;

  function copySection(e: React.MouseEvent) {
    e.stopPropagation();
    if (!text.trim()) return;
    void navigator.clipboard?.writeText(`[${soapKey}] ${label}:\n${text.trim()}`);
    toast.success(`Đã sao chép phần [${soapKey}] ${mainLabel}`);
  }

  function openSource(index: number, lineText: string) {
    if (!sourceMap?.available) return;
    const factIds = sourceItems?.[index]?.fact_ids || [];
    const turnIndices = Array.from(
      new Set(factIds.flatMap((factId) => (sourceMap.evidence[factId] || []).map((item) => item.turn_index))),
    );
    if (!turnIndices.length) return;
    openSourceEvidence({
      sectionLabel: label,
      lineText,
      turns: sourceMap.turns,
      matchedTurnIndices: turnIndices,
      recordingId: sourceMap.recording_id,
      turnAudio: sourceMap.turn_audio,
    });
  }

  return (
    <section className={`soap__sec soap__sec--${soapKey.toLowerCase()}`}>
      <div className="soap__head">
        <div className="soap__head-left">
          <span className={`soap__letter soap__letter--${soapKey.toLowerCase()}`}>{soapKey}</span>
          <div className="soap__title-group">
            <span className="soap__title-main">{mainLabel}</span>
            {subLabel ? <span className="soap__title-sub">{subLabel}</span> : null}
          </div>
        </div>

        <div className="soap__head-right">
          {reviewCount > 0 ? (
            <span
              className="soap__review-chip"
              data-count={reviewCount}
              title={`${reviewCount} dữ kiện trong mục này trợ lý chưa chắc chắn — bấm từng dòng để đối chiếu bản ghi`}
            >
              <Icon name="alert" size={11} />
              <span>{reviewCount} cần rà soát</span>
            </span>
          ) : null}
          {sourcedCount > 0 ? (
            <span
              className="soap__source-chip"
              data-count={sourcedCount}
              title={`${sourcedCount} dữ kiện có đối chiếu bản ghi hội thoại`}
            >
              <Icon name="transcript" size={11} />
              <span>{sourcedCount} trích dẫn</span>
            </span>
          ) : null}

          {!isApproved ? (
            <button
              type="button"
              className={`soap__action-btn${editing ? " is-active" : ""}`}
              title={editing ? `Xong sửa mục [${soapKey}]` : `Sửa mục [${soapKey}]`}
              onClick={() => setEditing((value) => !value)}
            >
              <Icon name={editing ? "check" : "note"} size={13} />
            </button>
          ) : null}

          {text.trim() ? (
            <button
              type="button"
              className="soap__action-btn"
              title={`Sao chép mục [${soapKey}]`}
              onClick={copySection}
            >
              <Icon name="copy" size={13} />
            </button>
          ) : null}
        </div>
      </div>

      {missingItem && !isApproved ? (
        <div className="soap__ask">
          <div className="soap__ask-head">
            <Icon name="alert" size={13} />
            <span>Chưa ghi nhận {MISSING_FIELD_LABEL[backendKey] || backendKey}</span>
          </div>
          <p className="soap__ask-question">{missingItem.question_hint}</p>
          <div className="soap__ask-actions">
            <Btn
              label={`Nhập ${MISSING_FIELD_LABEL[backendKey] || backendKey}`}
              size="sm"
              variant="primary"
              icon="note"
              onClick={() => setEditing(true)}
            />
            <Btn
              label={`Chưa có ${MISSING_FIELD_LABEL[backendKey] || backendKey}`}
              size="sm"
              onClick={() => void acknowledgeMissingField(missingItem.id)}
            />
          </div>
        </div>
      ) : null}

      {editing && !isApproved ? (
        <textarea
          className="soap__input"
          value={text}
          placeholder={`Nhập phần ${label.toLowerCase()}…`}
          autoFocus
          onChange={(event) => setSoapBlock(soapKey, event.target.value)}
          onBlur={() => setEditing(false)}
        />
      ) : (
        <div
          className={`soap__read${text.trim() ? "" : " is-empty"}${isApproved ? " is-locked" : ""}`}
          aria-label={`Phần ${label}`}
        >
          {text.trim() ? (
            <ul className="soap__list">
              {(() => {
                const lines = text
                  .split("\n")
                  .map((line) =>
                    line
                      .trim()
                      .replace(/^(?:(?:•\s*)+|(?:[-*]\s+)+|\d+[.)]\s+)/u, "")
                      .trim(),
                  )
                  .filter(Boolean);

                let contentIndex = -1;

                return lines.map((line, index) => {
                  if (isSoapSubsectionTitle(line)) {
                    return (
                      <li className="soap__subheading" key={index}>
                        {line}
                      </li>
                    );
                  }
                  contentIndex += 1;
                  const idx = contentIndex;

                  const sourceItem = sourceItems?.[idx];
                  const lineUnchanged = sourceItem?.text.trim() === line;
                  const factIds = lineUnchanged ? sourceItem?.fact_ids || [] : [];
                  const hasSource = factIds.some((factId) => (sourceMap?.evidence[factId]?.length ?? 0) > 0);
                  const reviewIssues = factIds.flatMap((factId) => factReview?.[factId]?.review_issue_types || []);
                  const needsReview = factIds.some((factId) => Boolean(factReview?.[factId]));
                  return (
                    <li
                      className={`soap__item${hasSource ? " soap__item--sourced" : ""}${
                        needsReview ? " soap__item--review" : ""
                      }`}
                      key={index}
                      role={hasSource ? "button" : undefined}
                      tabIndex={hasSource ? 0 : undefined}
                      title={hasSource ? "Bấm để xem đoạn nguồn trong bản ghi" : undefined}
                      onClick={hasSource ? () => openSource(idx, line) : undefined}
                      onKeyDown={
                        hasSource
                          ? (event) => {
                              if (event.key === "Enter" || event.key === " ") {
                                event.preventDefault();
                                openSource(idx, line);
                              }
                            }
                          : undefined
                      }
                    >
                      <span className="soap__bullet" aria-hidden="true" />
                      <span className="soap__item-text">{highlightClinical(line)}</span>
                      {needsReview ? (
                        <span className="soap__item-review" title={`${reviewReasonText(reviewIssues)}.`}>
                          <Icon name="alert" size={11} />
                          <span className="soap__item-review-text">Cần rà soát</span>
                        </span>
                      ) : null}
                      {hasSource ? (
                        <span className="soap__item-mark" aria-hidden="true">
                          <Icon name="transcript" size={11} />
                          <span className="soap__item-mark-text">Nguồn</span>
                        </span>
                      ) : null}
                    </li>
                  );
                });
              })()}
            </ul>
          ) : isUnrecorded && section ? (
            <span className="soap__unrecorded">
              <Chip label={section.placeholder || "Chưa ghi nhận"} tone="warn" />
              <span className="soap__unrecorded-detail">{section.placeholder_detail}</span>
            </span>
          ) : (
            isApproved ? "Không ghi nhận." : `Chưa có nội dung — bấm biểu tượng bút để nhập ${label.toLowerCase()}.`
          )}
        </div>
      )}
    </section>
  );
}

