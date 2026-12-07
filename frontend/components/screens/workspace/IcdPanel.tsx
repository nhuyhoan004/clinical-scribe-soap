/* components/screens/workspace/IcdPanel.tsx — tab Mã ICD.
 * ============================================================================
 *
 * Mã do trợ lý tra ra được LƯU cùng note (BL-016). Bác sĩ chủ động chấp nhận mã
 * phù hợp; các mã không chọn sẽ mặc định được bỏ trong cùng transaction ký.
 */

"use client";

import { Btn, Chip, IconBtn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { Banner, EmptyState } from "@/components/ui/states";
import { openOverlay, toast } from "@/lib/overlay";
import { AddIcdDialog } from "@/components/dialogs/AddIcdDialog";
import { useAppState } from "@/providers/AppStateProvider";
import { ApprovedNoteSeal } from "./ApprovedNoteSeal";

const STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  suggested: { label: "Mặc định bỏ khi ký", tone: "" },
  accepted: { label: "Đã chấp nhận", tone: "ok" },
  rejected: { label: "Đã bỏ", tone: "danger" },
};

const SCORE_FORMATTER = new Intl.NumberFormat("vi-VN", {
  maximumFractionDigits: 5,
});

export function IcdPanel() {
  const { note, icdSuggestions, decideIcd, setWorkspaceTab } = useAppState();

  if (!note) {
    return (
      <div className="card__body">
        <EmptyState
          title="Chưa có mã ICD"
          text="Mã ICD do trợ lý tra ra từ phần Đánh giá và được lưu cùng bản nháp. Sang tab “Soạn ghi chú” và bấm “Sinh bản nháp từ bản ghi”."
          iconName="icd"
          action={
            <Btn
              label="Sang tab Soạn ghi chú"
              variant="primary"
              size="sm"
              onClick={() => setWorkspaceTab("note")}
            />
          }
        />
      </div>
    );
  }

  const items = icdSuggestions || [];
  const pending = items.filter((item) => item.status === "suggested").length;
  const accepted = items.filter((item) => item.status === "accepted");
  // Note đã ký: lịch sử chỉ còn ý nghĩa tham khảo, nên chỉ hiển thị mã đã
  // chấp nhận — mã bị bỏ/chưa quyết định không còn hành động gì để làm với
  // chúng nữa, hiện lại chỉ gây nhiễu.
  const isFinal = note.status === "approved";
  const visibleItems = isFinal ? accepted : items;

  function copyAcceptedCodes() {
    if (!accepted.length) {
      toast.warn("Chưa có mã ICD nào được chấp nhận.");
      return;
    }
    const text = accepted.map((item) => `${item.code} - ${item.description}`).join("\n");
    void navigator.clipboard?.writeText(text);
    toast.success(`Đã sao chép ${accepted.length} mã ICD đã chọn.`);
  }
  // Chỉ xét mã AI: `reliability: 'review_only'` cũng là giá trị mặc định cho
  // mã bác sĩ tự thêm (BL-023) — tính cả mã đó vào đây sẽ hiện nhầm banner
  // "AI đang chạy chế độ suy giảm" chỉ vì bác sĩ vừa thêm một mã tay.
  const aiItems = items.filter((item) => item.source === "ai_suggested");
  const hasReviewOnly = aiItems.some((item) => item.reliability === "review_only");
  const hasTrustedExact = aiItems.some((item) => item.reliability === "trusted_exact");

  return (
    <div className="card__body">
      {isFinal ? <ApprovedNoteSeal /> : null}

      <div style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "10px", flexWrap: "wrap" }}>
        <div className="card__title">Mã ICD-10</div>
        <Chip
          label={pending ? `${pending} mã chưa chọn` : "Đã quyết định hết"}
          tone={pending ? "info" : "ok"}
        />

        <div style={{ marginLeft: "auto", display: "flex", gap: "8px" }}>
          {accepted.length ? (
            <Btn
              label={`Sao chép ${accepted.length} mã đã chọn`}
              size="sm"
              icon="copy"
              onClick={copyAcceptedCodes}
            />
          ) : null}

          {note.status === "approved" ? null : (
            <Btn
              label="Tìm & thêm mã ICD"
              size="sm"
              variant="primary"
              icon="search"
              onClick={() => openOverlay(<AddIcdDialog />)}
            />
          )}
        </div>
      </div>

      {hasReviewOnly ? (
        <div style={{ marginBottom: "14px" }}>
          <Banner
            text="ICD đang chạy ở chế độ lexical-only. Kết quả có thể thiếu mã hoặc xếp hạng không ổn định; cần bác sĩ/người mã hóa xác nhận."
            tone="danger"
          />
        </div>
      ) : hasTrustedExact ? (
        <div style={{ marginBottom: "14px" }}>
          <Banner
            text="Dense retrieval hiện không khả dụng. Mã dưới đây là kết quả khớp chính xác duy nhất từ danh mục và vẫn cần xác nhận thủ công."
            tone="warn"
          />
        </div>
      ) : null}

      {/* Nói MỘT LẦN cho cả danh sách.
          Trước đây câu này in lại dưới từng mã (`item.is_reference_only` luôn là
          true nên nó lặp ở mọi hàng) — đọc năm lần cùng một câu thì mắt bỏ qua nó,
          đúng ngược với mục đích của một lời nhắc an toàn. */}
      {visibleItems.length ? (
        <div className="table__meta" style={{ marginBottom: "10px" }}>
          Tất cả mã dưới đây là mã tham khảo — không dùng làm chẩn đoán chính.
        </div>
      ) : null}

      {visibleItems.length ? (
        visibleItems.map((item) => {
          const meta = STATUS_LABEL[item.status] ?? { label: item.status, tone: "" };
          return (
            <div className="icdrow" key={item.id}>
              <div className="icdrow__code">
                <div>{item.code}</div>
                {item.rank !== null || item.confidence !== null ? (
                  <div
                    className="icdrow__ranking"
                    title="Hạng sau bước xếp lại; điểm do bộ truy xuất ICD trả về"
                  >
                    {item.rank !== null ? <span>Hạng #{item.rank}</span> : null}
                    {item.confidence !== null ? (
                      <span>Điểm {SCORE_FORMATTER.format(item.confidence)}</span>
                    ) : null}
                  </div>
                ) : null}
              </div>
              <div className="icdrow__desc">
                {/* Chỉ tên mã. KHÔNG hiện `item.rationale`.
                    Danh sách đã xếp theo thứ hạng, nên dòng "Mã khớp thứ N với chẩn
                    đoán trong bản ghi" lặp lại đúng cái thứ tự mắt đã thấy — thêm
                    một dòng chữ cho mỗi hàng mà không thêm thông tin nào.
                    `rationale` vẫn được lưu trong CSDL để truy vết. */}
                <div>{item.description}</div>
              </div>
              <div className="icdrow__conf">
                {item.source === "clinician_added" ? (
                  <div className="icdrow__review-label">
                    <Chip label="Bác sĩ tự thêm" tone="info" />
                  </div>
                ) : item.reliability === "review_only" ? (
                  <div className="icdrow__review-label">
                    <Chip label="Chỉ hỗ trợ rà soát" tone="warn" />
                  </div>
                ) : null}
                {item.status === "accepted" ? (
                  <div className="icdrow__status">
                    <Chip label="Đã chấp nhận" tone="ok" />
                  </div>
                ) : item.status === "rejected" ? (
                  <div className="icdrow__status">
                    <Chip label="Đã bỏ" tone="danger" />
                  </div>
                ) : null}
                <div className="icdrow__actions">
                  {/* Danh mục ICD-10 của Bộ Y tế không phát hành URL cho từng mã
                      (dữ liệu nguồn là một tệp Excel), nên trích dẫn trỏ về từ
                      điển của chính trang. Mở tab mới để bác sĩ không mất chỗ
                      đang soạn dở. */}
                  <a
                    className="iconbtn"
                    href={`/icd?code=${encodeURIComponent(item.code)}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`Đối chiếu mã ${item.code} trong từ điển ICD-10`}
                    title={`Đối chiếu ${item.code} trong từ điển ICD-10 (mở tab mới)`}
                  >
                    <Icon name="icd" size={16} />
                  </a>
                  <IconBtn
                    name="copy"
                    label={`Sao chép mã ${item.code}`}
                    onClick={() => {
                      void navigator.clipboard?.writeText(`${item.code} - ${item.description}`);
                      toast.success(`Đã sao chép: ${item.code} - ${item.description}`);
                    }}
                  />
                  {note.status === "approved" ? null : (
                    <>
                      <IconBtn
                        name="check"
                        label={`Chấp nhận mã ${item.code}`}
                        onClick={() => void decideIcd(item.id, "accepted")}
                      />
                      <IconBtn
                        name="x"
                        label={`Bỏ mã ${item.code}`}
                        onClick={() => void decideIcd(item.id, "rejected")}
                      />
                    </>
                  )}
                </div>
              </div>
            </div>
          );
        })
      ) : isFinal ? (
        <EmptyState
          title="Không có mã ICD nào được chấp nhận"
          text="Note đã ký không có mã ICD nào được chọn."
          compact
          iconName="icd"
        />
      ) : (
        <EmptyState
          title="Trợ lý không tra được mã nào"
          text="Không có tín hiệu ICD đủ an toàn. Hệ thống không tạo mã thay thế — bác sĩ tự tra và thêm mã, hoặc rà soát lại phần Đánh giá."
          compact
          iconName="icd"
          action={
            <Btn
              label="Tìm & thêm mã ICD"
              variant="primary"
              size="sm"
              icon="search"
              onClick={() => openOverlay(<AddIcdDialog />)}
            />
          }
        />
      )}
    </div>
  );
}
