/* app/(shell)/encounters/[id]/page.tsx — bàn làm việc ca khám.
 * ============================================================================
 *
 * Bản tĩnh giữ ca khám đang mở trong `state.workspace` và không có URL riêng; ở
 * đây mỗi ca khám là một địa chỉ chia sẻ được, tải lại trang vẫn đúng chỗ.
 *
 * `?tab=` cho phép mở thẳng một mục (luồng "Ca khám demo" nhảy vào tab Soạn ghi
 * chú). Không có tham số thì mở tab Tóm tắt như trước.
 */

"use client";

import { Suspense, useEffect, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Card } from "@/components/ui/layout";
import { ErrorState, Skeleton } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { Tabs } from "@/components/ui/table";
import { SummaryPanel } from "@/components/screens/workspace/SummaryPanel";
import { TranscriptPanel } from "@/components/screens/workspace/TranscriptPanel";
import { NotePanel } from "@/components/screens/workspace/NotePanel";
import { IcdPanel } from "@/components/screens/workspace/IcdPanel";
import { VersionsPanel } from "@/components/screens/workspace/VersionsPanel";
import { CopilotCard } from "@/components/screens/workspace/CopilotCard";
import { SourceTranscriptPanel } from "@/components/screens/workspace/SourceTranscriptPanel";
import { SignOffDialog } from "@/components/dialogs/SignOffDialog";
import { WORK_TABS, type WorkTabKey } from "@/lib/constants";
import { openOverlay, toast } from "@/lib/overlay";
import { useAuth } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";

export default function WorkspacePage() {
  // `useSearchParams` cần một biên Suspense khi Next.js dựng sẵn khung trang.
  return (
    <Suspense fallback={null}>
      <WorkspaceScreen />
    </Suspense>
  );
}

function WorkspaceScreen() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const [copilotOpen, setCopilotOpen] = useState(false);
  const { isAdmin } = useAuth();
  const {
    workspace,
    workspaceTab,
    setWorkspaceTab,
    loadWorkspace,
    changeEncounterStatus,
    saveNote,
    note,
    sourceEvidence,
  } = useAppState();

  const id = decodeURIComponent(String(params.id));
  const requestedTab = searchParams.get("tab");
  const pendingRecordingId = searchParams.get("recording");

  useEffect(() => {
    // Provider sống xuyên suốt shell nên workspace của ca vừa rời đi vẫn còn
    // trong cache. Luôn nạp lại khi route này mount để transcript hoàn tất trong
    // lúc bác sĩ ở trang danh sách không bị che bởi danh sách rỗng cũ.
    void loadWorkspace(id, true);
  }, [id, loadWorkspace]);

  // Chạy SAU effect trên: `loadWorkspace` đặt lại tab về Tóm tắt ngay khi bắt đầu
  // nạp, nên tab yêu cầu qua URL phải ghi đè sau đó.
  useEffect(() => {
    if (!requestedTab) return;
    if (WORK_TABS.some((tab) => tab.key === requestedTab)) {
      setWorkspaceTab(requestedTab as WorkTabKey);
    }
  }, [requestedTab, setWorkspaceTab]);

  // Phím tắt bàn phím tiện dụng cho bác sĩ: Ctrl+S để lưu note, 1-5 chuyển tab nhanh
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (note && note.status !== "approved") {
          void saveNote();
          toast.success("Đã lưu bản nháp ghi chú (Ctrl+S).");
        }
        return;
      }

      const active = document.activeElement;
      const isInput =
        active?.tagName === "INPUT" ||
        active?.tagName === "TEXTAREA" ||
        active?.getAttribute("contenteditable") === "true";

      if (!isInput && !e.ctrlKey && !e.altKey && !e.metaKey) {
        const num = parseInt(e.key, 10);
        if (num >= 1 && num <= WORK_TABS.length) {
          e.preventDefault();
          const targetTab = WORK_TABS[num - 1];
          setWorkspaceTab(targetTab.key);
        }
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [note, saveNote, setWorkspaceTab]);

  if (!workspace || workspace.loading) {
    return <Card body={<Skeleton lines={6} />} flush />;
  }

  if (workspace.error) {
    return (
      <Card
        body={
          <ErrorState
            message={workspace.error.message}
            status={workspace.error.status}
            onRetry={() => void loadWorkspace(id, true)}
          />
        }
        flush
      />
    );
  }

  const encounter = workspace.encounter;
  const canClose = !isAdmin && encounter?.status === "open";
  const canSign = !isAdmin && note?.status !== "approved";
  const hasActions = canClose || canSign;

  return (
    <>
      <div className={`worksplit${copilotOpen || sourceEvidence ? "" : " worksplit--single"}`}>
        <Card
          className="card--fill"
          body={
            <>
              <div
                className="workspace-tabs-toolbar"
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  borderBottom: "1px solid var(--hairline)",
                  paddingRight: hasActions ? "14px" : "0px",
                  background: "var(--surface)",
                  flexWrap: "wrap",
                  gap: "8px",
                }}
              >
                <div style={{ flex: 1, minWidth: "280px" }}>
                  <Tabs
                    items={WORK_TABS}
                    activeKey={workspaceTab}
                    onPick={(key) => setWorkspaceTab(key as WorkTabKey)}
                  />
                </div>

                {hasActions ? (
                  <div style={{ display: "flex", alignItems: "center", gap: "8px", padding: "6px 0", flex: "none" }}>
                    {/* Thao tác quy trình: Đổi trạng thái ca khám */}
                    {canClose ? (
                      <Btn
                        label="Đóng ca khám"
                        size="sm"
                        icon="check"
                        onClick={() => void changeEncounterStatus("closed")}
                      />
                    ) : null}
                    {/* Thao tác chuyên môn chính: Ký duyệt ghi chú */}
                    {canSign ? (
                      <Btn
                        label="Ký ghi chú"
                        variant="primary"
                        size="sm"
                        icon="sign"
                        onClick={() => openOverlay(<SignOffDialog />)}
                      />
                    ) : null}
                  </div>
                ) : null}
              </div>

              <div id="work-panel" className="workpanel">
                <WorkPanel tab={workspaceTab} pendingRecordingId={pendingRecordingId} />
              </div>
            </>
          }
          flush
        />

        {/* Cột phải: đối chiếu nguồn (BL-051) chiếm chỗ trước, vì bác sĩ vừa chủ
            động bấm để xem — cùng lúc chỉ có một thứ ở cột này, giống trợ lý AI. */}
        {sourceEvidence ? (
          <SourceTranscriptPanel />
        ) : copilotOpen ? (
          <CopilotCard onClose={() => setCopilotOpen(false)} />
        ) : (
          <button
            type="button"
            className="copilot-floating-trigger"
            title="Mở Trợ lý ghi chú"
            onClick={() => setCopilotOpen(true)}
          >
            <Icon name="copilot" size={16} />
            <span>Mở trợ lý</span>
          </button>
        )}
      </div>
    </>
  );
}

function WorkPanel({ tab, pendingRecordingId }: { tab: WorkTabKey; pendingRecordingId: string | null }) {
  switch (tab) {
    case "transcript":
      return <TranscriptPanel pendingRecordingId={pendingRecordingId} />;
    case "note":
      return <NotePanel />;
    case "icd":
      return <IcdPanel />;
    case "versions":
      return <VersionsPanel />;
    default:
      return <SummaryPanel />;
  }
}
