/* components/ui/lists.tsx — danh sách định nghĩa, danh sách đánh số, hàng người. */

import type { ReactNode } from "react";
import { Avatar } from "./primitives";

export function DefRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="defrow">
      <div className="defrow__k">{label}</div>
      <div className="defrow__v">
        {typeof value === "string" || typeof value === "number" || value === null || value === undefined ? (
          <span>{value ?? "—"}</span>
        ) : (
          value
        )}
      </div>
    </div>
  );
}

export function DefList({ children }: { children: ReactNode }) {
  return <div className="deflist">{children}</div>;
}

export type NumListItem = { title: string; sub?: string; end?: ReactNode };

export function NumList({ items }: { items: NumListItem[] }) {
  return (
    <div className="numlist">
      {items.map((item, index) => (
        <div className="numlist__item" key={index}>
          <span className="numlist__n">{String(index + 1)}</span>
          <div style={{ minWidth: 0 }}>
            <div className="numlist__title">{item.title}</div>
            {item.sub ? <div className="numlist__sub">{item.sub}</div> : null}
          </div>
          {item.end || null}
        </div>
      ))}
    </div>
  );
}

export function PersonRow({ name, sub, end }: { name: string; sub?: string; end?: ReactNode }) {
  return (
    <div className="personrow">
      <Avatar name={name} size="sm" />
      <div style={{ minWidth: 0 }}>
        <div className="personrow__name">{name}</div>
        {sub ? <div className="personrow__sub">{sub}</div> : null}
      </div>
      {end ? <div className="personrow__end">{end}</div> : null}
    </div>
  );
}
