/* components/ui/table.tsx — bảng, ô hai dòng, phân trang, tab, hàng công cụ. */

"use client";

import type { ReactNode } from "react";
import { Avatar } from "./primitives";
import { Icon } from "./Icon";

export type Column = {
  key?: string;
  label: string;
  align?: "left" | "center" | "right";
  sortable?: boolean;
};

export type TableSort = {
  key: string;
  direction: "asc" | "desc";
};

/**
 * `rows` là mảng mảng ô — mỗi ô là chuỗi hoặc node. Trên màn hình hẹp bảng đổi
 * sang dạng thẻ xếp chồng, nên mỗi <td> phải mang `data-label` để CSS in lại tên
 * cột.
 */
export function Table({
  columns,
  rows,
  stack = true,
  sort,
  onSort,
}: {
  columns: Column[];
  rows: ReactNode[][];
  stack?: boolean;
  sort?: TableSort;
  onSort?: (key: string) => void;
}) {
  const sortableColumns = columns.filter(
    (column): column is Column & { key: string } =>
      Boolean(column.sortable && column.key && column.label && onSort),
  );

  const sortButton = (column: Column & { key: string }, mobile = false) => {
    const active = sort?.key === column.key;
    const nextDirection = active && sort.direction === "asc" ? "giảm dần" : "tăng dần";
    return (
      <button
        className={`table__sort${active ? " is-active" : ""}${mobile ? " table__sort--mobile" : ""}`}
        type="button"
        aria-label={`Sắp xếp ${column.label} ${nextDirection}`}
        onClick={() => onSort?.(column.key)}
      >
        <span>{column.label}</span>
        <span className="table__sort-indicator" aria-hidden="true">
          {active ? (sort.direction === "asc" ? "↑" : "↓") : "↕"}
        </span>
      </button>
    );
  };

  return (
    <div className="tablewrap">
      {sortableColumns.length ? (
        <div className="table__mobile-sort" role="group" aria-label="Sắp xếp danh sách">
          <span className="table__mobile-sort-label">Sắp xếp:</span>
          {sortableColumns.map((column) => (
            <span key={column.key}>{sortButton(column, true)}</span>
          ))}
        </div>
      ) : null}
      <table className={`table${stack === false ? "" : " table--stack"}`}>
        <thead>
          <tr>
            {columns.map((col, index) => {
              const sortable = Boolean(col.sortable && col.key && col.label && onSort);
              const active = sortable && sort?.key === col.key;
              return (
                <th
                  key={col.key ?? `${col.label}-${index}`}
                  style={col.align ? { textAlign: col.align } : undefined}
                  aria-sort={
                    sortable
                      ? active
                        ? sort?.direction === "asc"
                          ? "ascending"
                          : "descending"
                        : "none"
                      : undefined
                  }
                >
                  {sortable ? (
                    sortButton(col as Column & { key: string })
                  ) : (
                    <span className="table__heading">{col.label}</span>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((cells, rowIndex) => (
            <tr key={rowIndex}>
              {cells.map((cell, index) => {
                const col = columns[index] || ({ label: "" } as Column);
                return (
                  <td
                    key={index}
                    data-label={col.label || ""}
                    className={col.align === "right" ? "table__actions" : undefined}
                    style={col.align && col.align !== "right" ? { textAlign: col.align } : undefined}
                  >
                    {cell}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Ô hai dòng có ảnh đại diện — mẫu lặp nhiều nhất trong ảnh tham chiếu. */
export function CellPerson({
  name,
  sub,
  noAvatar,
}: {
  name: string;
  sub?: string;
  noAvatar?: boolean;
}) {
  return (
    <div className="cellstack">
      {noAvatar ? null : <Avatar name={name} size="sm" />}
      <div className="cellstack__text">
        <div className="table__primary">{name}</div>
        {sub ? <div className="table__meta">{sub}</div> : null}
      </div>
    </div>
  );
}

/**
 * Phân trang kiểu «  ‹  1 2 3 … 10  ›  ». Rút gọn khi nhiều trang để hàng nút
 * không bao giờ tràn.
 */
export function Pager({
  page,
  pages,
  onGo,
}: {
  page: number;
  pages: number;
  onGo: (page: number) => void;
}) {
  if (pages <= 1) return null;

  const numbers: (number | "gap")[] = [];
  const window_ = new Set([1, pages, page, page - 1, page + 1]);
  for (let n = 1; n <= pages; n += 1) {
    if (!window_.has(n)) continue;
    const last = numbers[numbers.length - 1];
    if (numbers.length && typeof last === "number" && n - last > 1) {
      numbers.push("gap");
    }
    numbers.push(n);
  }

  const mk = (
    label: string,
    target: number,
    opts: { active?: boolean; disabled?: boolean; ariaLabel?: string; key: string },
  ) => (
    <button
      key={opts.key}
      className={`pager__btn${opts.active ? " is-active" : ""}`}
      type="button"
      disabled={opts.disabled}
      aria-label={opts.ariaLabel}
      aria-current={opts.active ? "page" : undefined}
      onClick={() => onGo(target)}
    >
      {label}
    </button>
  );

  return (
    <div className="pager">
      {mk("«", 1, { disabled: page === 1, ariaLabel: "Trang đầu", key: "first" })}
      {mk("‹", page - 1, { disabled: page === 1, ariaLabel: "Trang trước", key: "prev" })}
      {numbers.map((n, index) =>
        n === "gap" ? (
          <span className="pager__gap" key={`gap-${index}`}>
            …
          </span>
        ) : (
          mk(String(n), n, { active: n === page, key: `p-${n}` })
        ),
      )}
      {mk("›", page + 1, { disabled: page === pages, ariaLabel: "Trang sau", key: "next" })}
      {mk("»", pages, { disabled: page === pages, ariaLabel: "Trang cuối", key: "last" })}
    </div>
  );
}

export type TabItem = { key: string; label: string; count?: number };

export function Tabs({
  items,
  activeKey,
  onPick,
}: {
  items: readonly TabItem[];
  activeKey: string;
  onPick: (key: string) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {items.map((item) => (
        <button
          key={item.key}
          className={`tab${item.key === activeKey ? " is-active" : ""}`}
          type="button"
          role="tab"
          aria-selected={item.key === activeKey ? "true" : "false"}
          onClick={() => onPick(item.key)}
        >
          <span>{item.label}</span>
          {item.count !== undefined ? <span className="tab__count">{item.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

/** Hàng công cụ trên bảng: ô tìm + nút lọc bên trái, hành động bên phải. */
export function Toolbar({
  placeholder,
  value,
  onSearch,
  filters,
  actions,
}: {
  placeholder?: string;
  value?: string;
  onSearch?: (value: string) => void;
  filters?: ReactNode[];
  actions?: ReactNode[];
}) {
  const visibleActions = (actions || []).filter(Boolean);
  return (
    <div className="toolbar">
      {onSearch ? (
        <div className="toolbar__search">
          <Icon name="search" size={15} />
          <input
            className="input"
            type="search"
            placeholder={placeholder || "Tìm kiếm"}
            value={value || ""}
            aria-label={placeholder || "Tìm kiếm"}
            onChange={(event) => onSearch(event.target.value)}
          />
        </div>
      ) : null}
      {filters || null}
      {visibleActions.length ? <div className="toolbar__end">{visibleActions}</div> : null}
    </div>
  );
}
