/* components/ui/overlay.tsx — hộp thoại, ngăn kéo, chỉ báo các bước. */

"use client";

import { Fragment, type ReactNode } from "react";
import { IconBtn } from "./primitives";
import { Icon, type IconName } from "./Icon";
import { closeLayers } from "@/lib/overlay";

/**
 * Hộp thoại giữa màn hình. `headExtra` chèn thêm nội dung vào dải tiêu đề, ngay
 * trước nút đóng — chỗ nhãn Demo của biểu mẫu ký ghi chú.
 */
export function Modal({
  title,
  body,
  foot,
  wide,
  headExtra,
}: {
  title: string;
  body: ReactNode;
  foot?: ReactNode;
  wide?: boolean;
  headExtra?: ReactNode;
}) {
  return (
    <div className={`modal${wide ? " modal--wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
      <div className="modal__head">
        <div className="modal__title">{title}</div>
        {headExtra || null}
        <div style={{ marginLeft: "auto" }}>
          <IconBtn name="x" label="Đóng" plain onClick={closeLayers} />
        </div>
      </div>
      <div className="modal__body">{body}</div>
      {foot ? <div className="modal__foot">{foot}</div> : null}
    </div>
  );
}

export function Drawer({ title, body }: { title: string; body: ReactNode }) {
  return (
    <aside className="drawer" role="dialog" aria-modal="true" aria-label={title}>
      <div className="drawer__head">
        <div className="modal__title">{title}</div>
        <div style={{ marginLeft: "auto" }}>
          <IconBtn name="x" label="Đóng" plain onClick={closeLayers} />
        </div>
      </div>
      <div className="drawer__body">{body}</div>
    </aside>
  );
}

export type StepItem = { label: string; icon?: IconName };

/**
 * Chỉ báo các bước. Truyền `onPick` để bấm nhảy thẳng tới bước bất kỳ — biểu mẫu
 * ký không bắt buộc đi tuần tự, bác sĩ xem lại mục nào cũng được.
 */
export function Steps({
  items,
  current,
  onPick,
}: {
  items: StepItem[];
  current: number;
  onPick?: (index: number) => void;
}) {
  return (
    <div className="steps">
      {items.map((item, index) => {
        const state = index === current ? "is-current" : index < current ? "is-done" : "";
        const inner = (
          <>
            <span className="step__dot">
              <Icon name={item.icon || "check"} size={16} />
            </span>
            <span className="step__n">{`Bước ${index + 1}`}</span>
            <span className="step__label">{item.label}</span>
          </>
        );

        return (
          // Fragment chứ không phải <div>: `.steps` là flex, thêm một lớp bọc
          // thật vào giữa là các bước không còn giãn đúng nữa.
          <Fragment key={index}>
            {onPick ? (
              <button
                className={`step ${state}`}
                type="button"
                aria-current={index === current ? "step" : undefined}
                onClick={() => onPick(index)}
              >
                {inner}
              </button>
            ) : (
              <div className={`step ${state}`} aria-current={index === current ? "step" : undefined}>
                {inner}
              </div>
            )}
            {index < items.length - 1 ? <div className={`step__bar${index < current ? " is-done" : ""}`} /> : null}
          </Fragment>
        );
      })}
    </div>
  );
}
