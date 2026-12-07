/* components/ui/layout.tsx — khối bố cục: đầu trang, thẻ, thẻ chỉ số. */

import type { ReactNode } from "react";
import { Delta, Tile } from "./primitives";
import type { IconName } from "./Icon";

export function PageHead({
  title,
  sub,
  actions,
}: {
  title: ReactNode;
  sub?: string;
  actions?: ReactNode[];
}) {
  const visible = (actions || []).filter(Boolean);
  return (
    <div className="pagehead">
      <div style={{ minWidth: 0 }}>
        {typeof title === "string" ? (
          <h1 className="pagehead__title" id="page-title">
            {title}
          </h1>
        ) : (
          <div className="pagehead__title" id="page-title">
            {title}
          </div>
        )}
        {sub ? <p className="pagehead__sub">{sub}</p> : null}
      </div>
      {visible.length ? <div className="pagehead__actions">{visible}</div> : null}
    </div>
  );
}

export type CardHead = {
  icon?: IconName;
  iconVariant?: string;
  eyebrow?: string;
  title?: string;
  sub?: string;
  tools?: ReactNode[];
  divided?: boolean;
};

/**
 * Thẻ chuẩn. `head` nhận {icon, eyebrow, title, sub, tools}; `body` là nội dung;
 * đặt `flush` khi bên trong là bảng (bảng tự lo padding).
 */
export function Card({
  head,
  body,
  foot,
  flush,
  className,
}: {
  head?: CardHead;
  body?: ReactNode;
  foot?: ReactNode;
  flush?: boolean;
  className?: string;
}) {
  const tools = (head?.tools || []).filter(Boolean);
  return (
    <section className={`card${className ? ` ${className}` : ""}`}>
      {head ? (
        <div className={`card__head${head.divided ? " card__head--divided" : ""}`}>
          {head.icon ? <Tile name={head.icon} variant={head.iconVariant} /> : null}
          <div className="card__headtext">
            {head.eyebrow ? <div className="card__eyebrow">{head.eyebrow}</div> : null}
            <div className="card__title">{head.title}</div>
            {head.sub ? <div className="card__sub">{head.sub}</div> : null}
          </div>
          {tools.length ? <div className="card__tools">{tools}</div> : null}
        </div>
      ) : null}

      {body ? <div className={`card__body${flush ? " card__body--flush" : ""}`}>{body}</div> : null}

      {foot ? <div className="card__foot">{foot}</div> : null}
    </section>
  );
}

/**
 * Thẻ chỉ số. Đặt `demo` khi số liệu lấy từ `lib/mock.ts` — khi đó thẻ mang thêm
 * dấu nhỏ có tooltip, và thẻ Demo đầy đủ hiện ở chân thẻ.
 */
export function Kpi({
  icon,
  label,
  hint,
  value,
  deltaValue,
  deltaDir,
  demo,
}: {
  icon: IconName;
  label: string;
  hint?: string;
  value: string;
  deltaValue?: string;
  deltaDir?: "up" | "down";
  demo?: boolean;
}) {
  return (
    <section className="card kpi">
      <div className="kpi__top">
        <Tile name={icon} />
        <div style={{ minWidth: 0 }}>
          <div className="kpi__label">{label}</div>
          {hint ? <div className="kpi__hint">{hint}</div> : null}
        </div>
        {demo ? (
          <span
            className="chip chip--demo"
            style={{ marginLeft: "auto", padding: "2px 7px", fontSize: "10px" }}
            title="Demo UI — API integration pending"
          >
            Demo
          </span>
        ) : null}
      </div>
      <div className="kpi__row">
        <div className="kpi__value">{value}</div>
        {deltaValue ? <Delta value={deltaValue} direction={deltaDir} /> : null}
      </div>
    </section>
  );
}
