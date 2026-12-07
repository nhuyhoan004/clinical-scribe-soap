/* components/dialogs/SignOffDialog.tsx — ký duyệt note (BL-055).
 * ============================================================================
 *
 * Không còn là nguyên mẫu: `POST /notes/{id}/sign` chuyển note `draft` → `approved`,
 * khoá nội dung và ghi một phiên bản vào `note_versions`.
 *
 * Hai ô tick ở đây là LỜI KHAI của bác sĩ rằng đã đọc — không kiểm chứng được
 * từ dữ liệu, nên chúng phải do chính bác sĩ bấm, không được gửi cứng.
 *
 * Điều kiện còn lại thì máy chủ tự tra từ CSDL (mục còn thiếu, mã ICD chưa
 * chọn). Hộp thoại chỉ hiện lại đúng câu lỗi máy chủ trả về thay vì tự suy luận,
 * để hai bên không bao giờ lệch nhau về luật.
 */

"use client";

import { useState } from "react";
import { Modal, Steps, type StepItem } from "@/components/ui/overlay";
import { Banner, EmptyState } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { DefList, DefRow } from "@/components/ui/lists";
import { closeLayers } from "@/lib/overlay";
import { useUser } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";

const STEPS: StepItem[] = [
  { label: "Soát nội dung", icon: "note" },
  { label: "Xác nhận mã ICD", icon: "icd" },
  { label: "Ký duyệt", icon: "sign" },
];

export function SignOffDialog() {
  const user = useUser();
  const { soapText, note, icdSuggestions, noteDirty, signNote, checklist } = useAppState();
  const [stepIndex, setStepIndex] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reviewedContent, setReviewedContent] = useState(false);
  const [reviewedIcd, setReviewedIcd] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const pendingIcd = (icdSuggestions || []).filter((item) => item.status === "suggested").length;
  // Cảnh báo CHỈ liệt kê thứ bác sĩ làm được gì đó với nó: hai ô xác nhận, và
  // mục Chẩn đoán/Chỉ định còn trống.
  //
  // Cố ý BỎ QUA các dòng `review:` — đó là nội dung guardrail đã giữ lại vì
  // không neo được nguồn. Hệ thống làm đúng việc của nó, và bác sĩ không có thao
  // tác nào để xử lý chúng. Nhắc tới chỉ thêm nhiễu đúng lúc họ muốn xong việc.
  // Chúng vẫn được đóng lại lúc ký và ghi vào `auto_acknowledged_fields` của
  // phiên bản đã ký, nên vẫn tra lại được.
  const ASKABLE: Record<string, string> = {
    assessment: "Chưa ghi nhận chẩn đoán — sẽ lưu là “chưa có”",
    plan: "Chưa ghi nhận chỉ định — sẽ lưu là “chưa có”",
  };
  const unconfirmed: { key: string; text: string }[] = [
    ...(reviewedContent ? [] : [{ key: "content", text: "Chưa xác nhận đã đọc lại nội dung SOAP" }]),
    ...(reviewedIcd ? [] : [{ key: "icd", text: "Chưa xác nhận đã rà soát mã ICD" }]),
    ...(checklist?.items || [])
      .filter((item) => !item.is_acknowledged && ASKABLE[item.field])
      .map((item) => ({ key: item.id, text: ASKABLE[item.field] })),
  ];

  function body() {
    if (!note) {
      return (
        <EmptyState
          title="Chưa có bản nháp để ký"
          text="Sang tab “Soạn ghi chú” và bấm “Sinh bản nháp từ bản ghi” trước."
          iconName="note"
          compact
        />
      );
    }

    if (stepIndex === 0) {
      return (
        <>
          <Banner
            text="Bác sĩ chịu trách nhiệm cuối cùng về nội dung ghi chú. Trợ lý chỉ hỗ trợ soạn thảo."
            tone="warn"
            title="Trước khi ký:"
          />
          <div style={{ marginTop: "16px" }}>
            <DefList>
              <DefRow label="Chủ quan" value={soapText.S.slice(0, 90) || "—"} />
              <DefRow label="Khách quan" value={soapText.O.slice(0, 90) || "—"} />
              <DefRow label="Đánh giá" value={soapText.A.slice(0, 90) || "—"} />
              <DefRow label="Kế hoạch" value={soapText.P.slice(0, 90) || "—"} />
            </DefList>
          </div>
          {/* Bốn dòng trên là chữ trong ô soạn thảo. Nếu nó còn khác bản trên máy
              chủ thì nói rõ: lệnh ký sẽ lưu phần sửa này trước, để bác sĩ ký đúng
              cái vừa đọc. */}
          {noteDirty ? (
            <div style={{ marginTop: "14px" }}>
              <Banner text="Bản nháp còn phần sửa chưa lưu. Bấm “Ký duyệt” sẽ lưu phần sửa đó lên máy chủ trước khi ký." tone="info" />
            </div>
          ) : null}

          <label className="signoff__attest">
            <input
              className="check"
              type="checkbox"
              checked={reviewedContent}
              onChange={(event) => setReviewedContent(event.target.checked)}
            />
            <span>Tôi đã đọc lại toàn bộ nội dung SOAP và các mục “Chưa ghi nhận”.</span>
          </label>
        </>
      );
    }

    if (stepIndex === 1) {
      const items = icdSuggestions || [];
      if (!items.length) {
        return (
          <>
            <EmptyState
              title="Không có mã ICD nào"
              text="Trợ lý không tra được mã cho ca khám này."
              iconName="icd"
              compact
            />
            <label className="signoff__attest">
              <input
                className="check"
                type="checkbox"
                checked={reviewedIcd}
                onChange={(event) => setReviewedIcd(event.target.checked)}
              />
              <span>Tôi xác nhận ca khám này không có mã ICD cần duyệt.</span>
            </label>
          </>
        );
      }
      return (
        <>
          {pendingIcd ? (
            <div style={{ marginBottom: "12px" }}>
              <Banner text={`${pendingIcd} mã chưa chọn sẽ mặc định được bỏ khi ký.`} tone="info" />
            </div>
          ) : null}
          {items.map((item) => (
            <div className="icdrow" key={item.id}>
              <span className="icdrow__code">{item.code}</span>
              <div className="icdrow__desc">{item.description}</div>
              <Chip
                label={item.status === "accepted" ? "Chấp nhận" : item.status === "rejected" ? "Đã bỏ" : "Sẽ bỏ khi ký"}
                tone={item.status === "accepted" ? "ok" : ""}
              />
            </div>
          ))}

          <label className="signoff__attest">
            <input
              className="check"
              type="checkbox"
              checked={reviewedIcd}
              onChange={(event) => setReviewedIcd(event.target.checked)}
            />
            <span>
              Tôi đã rà soát danh sách mã ICD
              {pendingIcd ? `; ${pendingIcd} mã chưa chọn sẽ được bỏ khi ký` : ""}.
            </span>
          </label>
        </>
      );
    }

    return (
      <div className="formgrid">
        {confirming && unconfirmed.length ? (
          <div className="field formgrid__full">
            <div className="signoff__warn">
              <div className="signoff__warn-head">Ký khi chưa xác nhận hết</div>
              <ul className="signoff__warn-list">
                {unconfirmed.map((item) => (
                  <li key={item.key}>{item.text}</li>
                ))}
              </ul>
              <p className="signoff__warn-foot">
                Bấm “Vẫn ký duyệt” để ký. Những mục trên sẽ được ghi vào phiên bản đã ký đúng như hiện trạng.
              </p>
            </div>
          </div>
        ) : null}
        <div className="field formgrid__full">
          <span className="field__label">Bác sĩ ký</span>
          <input className="input" defaultValue={user.display_name} readOnly />
        </div>
        <div className="field formgrid__full">
          <Banner
            text="Bấm “Ký duyệt” sẽ bỏ các mã ICD chưa chọn, chuyển note sang trạng thái đã ký, khoá nội dung và ghi lại một phiên bản. Không hoàn tác được."
            tone="warn"
          />
        </div>
      </div>
    );
  }

  async function sign() {
    // Chưa xác nhận đủ thì hiện cảnh báo một lần, không chặn. Bấm lần nữa là ký.
    if (unconfirmed.length && !confirming) {
      setConfirming(true);
      setStepIndex(STEPS.length - 1);
      return;
    }
    setBusy(true);
    setError(null);
    const problem = await signNote({ reviewedContent, reviewedIcd });
    if (problem) {
      setError(problem);
      setBusy(false);
      return;
    }
    closeLayers();
  }

  return (
    <Modal
      title="Ký duyệt ghi chú lâm sàng"
      wide
      body={
        <>
          <Steps items={STEPS} current={stepIndex} onPick={setStepIndex} />
          <div>{body()}</div>
          {error ? (
            <div style={{ marginTop: "14px" }}>
              <Banner text={error} tone="danger" title="Máy chủ từ chối ký:" />
            </div>
          ) : null}
        </>
      }
      foot={
        <>
          <Btn label="Huỷ" onClick={closeLayers} />
          <Btn label="Trước" icon="back" disabled={stepIndex === 0} onClick={() => setStepIndex((i) => i - 1)} />
          <Btn
            label="Sau"
            iconEnd="fwd"
            disabled={stepIndex === STEPS.length - 1}
            onClick={() => setStepIndex((i) => i + 1)}
          />
          <Btn
            // Bác sĩ quay lại tick đủ thì nhãn phải trở về bình thường, không
            // kẹt ở "Vẫn ký duyệt" trong khi chẳng còn gì để bỏ qua.
            label={busy ? "Đang ký…" : confirming && unconfirmed.length ? "Vẫn ký duyệt" : "Ký duyệt"}
            variant="primary"
            icon="sign"
            disabled={busy || !note || note.status === "approved"}
            onClick={() => void sign()}
          />
        </>
      }
    />
  );
}
