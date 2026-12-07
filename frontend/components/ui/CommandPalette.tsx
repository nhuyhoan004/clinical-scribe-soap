/* components/ui/CommandPalette.tsx — Thanh tìm kiếm toàn cục (Ctrl+K).
 * ============================================================================
 *
 * Cho phép tìm nhanh bệnh nhân, ca khám, tra cứu ICD-10 và phím tắt điều hướng
 * tức thì từ bất kỳ màn hình nào.
 */

"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Icon } from "@/components/ui/Icon";
import { CreateEncounterDialog } from "@/components/dialogs/CreateEncounterDialog";
import { openOverlay } from "@/lib/overlay";
import { patientLabel } from "@/lib/people";
import { shortId } from "@/lib/format";
import { icdSearch } from "@/lib/api";
import type { IcdCatalogNode } from "@/lib/types";
import { useAppState } from "@/providers/AppStateProvider";
import { useAuth } from "@/providers/AuthProvider";

type NavAction = {
  id: string;
  group: "navigation" | "action";
  label: string;
  sub?: string;
  icon: string;
  action: () => void;
};

export function CommandPalette({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  const router = useRouter();
  const { openEncounters } = useAppState();
  const { isAdmin } = useAuth();

  const [query, setQuery] = useState("");
  const [icdResults, setIcdResults] = useState<IcdCatalogNode[]>([]);
  const [selectedIndex, setSelectedIndex] = useState(0);

  const inputRef = useRef<HTMLInputElement>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Mở ra là tự động focus ô nhập liệu
  useEffect(() => {
    if (isOpen) {
      setQuery("");
      setIcdResults([]);
      setSelectedIndex(0);
      setTimeout(() => inputRef.current?.focus(), 50);
    }
  }, [isOpen]);

  // Tra cứu ICD khi gõ từ khoá
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setIcdResults([]);
      return;
    }
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(async () => {
      try {
        const res = await icdSearch({ q, limit: 4, offset: 0 });
        if (res.ok) {
          const body = await res.json();
          setIcdResults(body.items || []);
        }
      } catch {
        // Bỏ qua lỗi ngầm
      }
    }, 200);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [query]);

  // Danh mục điều hướng và hành động nhanh
  const staticActions: NavAction[] = [
    {
      id: "create-enc",
      group: "action",
      label: "Tạo ca khám mới",
      sub: "Mở hộp thoại tiếp nhận",
      icon: "plus",
      action: () => {
        onClose();
        openOverlay(<CreateEncounterDialog />);
      },
    },
    {
      id: "nav-encounters",
      group: "navigation",
      label: "Danh sách ca khám",
      sub: "/encounters",
      icon: "encounters",
      action: () => {
        onClose();
        router.push("/encounters");
      },
    },
    {
      id: "nav-queue",
      group: "navigation",
      label: "Việc cần làm",
      sub: "/queue",
      icon: "queue",
      action: () => {
        onClose();
        router.push("/queue");
      },
    },
    {
      id: "nav-icd",
      group: "navigation",
      label: "Từ điển ICD-10",
      sub: "/icd",
      icon: "icd",
      action: () => {
        onClose();
        router.push("/icd");
      },
    },
    {
      id: "nav-settings",
      group: "navigation",
      label: "Hồ sơ & Cài đặt",
      sub: "/settings",
      icon: "settings",
      action: () => {
        onClose();
        router.push("/settings");
      },
    },
  ];

  if (isAdmin) {
    staticActions.push(
      {
        id: "nav-analytics",
        group: "navigation",
        label: "Phân tích vận hành",
        sub: "/admin/analytics",
        icon: "chart",
        action: () => {
          onClose();
          router.push("/admin/analytics");
        },
      },
      {
        id: "nav-audit",
        group: "navigation",
        label: "Nhật ký kiểm toán",
        sub: "/admin/audit",
        icon: "audit",
        action: () => {
          onClose();
          router.push("/admin/audit");
        },
      },
      {
        id: "nav-users",
        group: "navigation",
        label: "Quản lý tài khoản",
        sub: "/admin/users",
        icon: "users",
        action: () => {
          onClose();
          router.push("/admin/users");
        },
      },
    );
  }

  // Lọc danh sách ca khám theo từ khoá
  const filteredEncounters = openEncounters
    .filter((enc) => {
      if (!query.trim()) return true;
      const name = patientLabel(enc).toLowerCase();
      const code = (enc.patient_identifier || "").toLowerCase();
      const q = query.toLowerCase();
      return name.includes(q) || code.includes(q);
    })
    .slice(0, 5);

  // Lọc hành động
  const filteredActions = staticActions.filter((item) => {
    if (!query.trim()) return true;
    return item.label.toLowerCase().includes(query.toLowerCase());
  });

  // Gom toàn bộ danh sách phẳng để điều khiển bằng phím mũi tên
  type FlatItem =
    | { type: "action"; data: NavAction }
    | { type: "encounter"; data: typeof openEncounters[0] }
    | { type: "icd"; data: IcdCatalogNode };

  const flatItems: FlatItem[] = [
    ...filteredActions.map((data) => ({ type: "action" as const, data })),
    ...filteredEncounters.map((data) => ({ type: "encounter" as const, data })),
    ...icdResults.map((data) => ({ type: "icd" as const, data })),
  ];

  function executeItem(item: FlatItem) {
    if (item.type === "action") {
      item.data.action();
    } else if (item.type === "encounter") {
      onClose();
      router.push(`/encounters/${encodeURIComponent(item.data.id)}`);
    } else if (item.type === "icd") {
      onClose();
      router.push(`/icd`);
    }
  }

  // Điều khiển phím lên/xuống/enter/esc
  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex((prev) => (prev + 1 < flatItems.length ? prev + 1 : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex((prev) => (prev - 1 >= 0 ? prev - 1 : flatItems.length - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (flatItems[selectedIndex]) {
        executeItem(flatItems[selectedIndex]);
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  }

  if (!isOpen) return null;

  let currentIndexTracker = 0;

  return (
    <div
      className="command-palette__overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="command-palette__dialog" role="dialog" aria-modal="true" aria-label="Tìm kiếm toàn cục">
        <div className="command-palette__head">
          <span className="command-palette__icon">
            <Icon name="search" size={18} />
          </span>
          <input
            ref={inputRef}
            className="command-palette__input"
            placeholder="Tìm bệnh nhân, ca khám, mã ICD hoặc thao tác…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
            onKeyDown={handleKeyDown}
          />
        </div>

        <div className="command-palette__body">
          {/* Nhóm Hành động & Điều hướng */}
          {filteredActions.length ? (
            <div style={{ marginBottom: "8px" }}>
              <div className="command-group__title">Thao tác & Điều hướng</div>
              {filteredActions.map((item) => {
                const itemIndex = currentIndexTracker++;
                const isSelected = itemIndex === selectedIndex;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`command-item${isSelected ? " is-selected" : ""}`}
                    onClick={() => executeItem({ type: "action", data: item })}
                  >
                    <span className="command-item__icon">
                      <Icon name={item.icon} size={14} />
                    </span>
                    <span className="command-item__label">{item.label}</span>
                    {item.sub ? <span className="command-item__sub">{item.sub}</span> : null}
                  </button>
                );
              })}
            </div>
          ) : null}

          {/* Nhóm Ca khám gần đây */}
          {filteredEncounters.length ? (
            <div style={{ marginBottom: "8px" }}>
              <div className="command-group__title">Ca khám ({filteredEncounters.length})</div>
              {filteredEncounters.map((enc) => {
                const itemIndex = currentIndexTracker++;
                const isSelected = itemIndex === selectedIndex;
                return (
                  <button
                    key={enc.id}
                    type="button"
                    className={`command-item${isSelected ? " is-selected" : ""}`}
                    onClick={() => executeItem({ type: "encounter", data: enc })}
                  >
                    <span className="command-item__icon">
                      <Icon name="encounters" size={14} />
                    </span>
                    <span className="command-item__label">{patientLabel(enc)}</span>
                    <span className="command-item__sub">
                      {enc.patient_identifier || shortId(enc.id)} · {enc.encounter_type || "Khám bệnh"}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : null}

          {/* Nhóm Mã ICD-10 */}
          {icdResults.length ? (
            <div style={{ marginBottom: "8px" }}>
              <div className="command-group__title">Từ điển ICD-10</div>
              {icdResults.map((node) => {
                const itemIndex = currentIndexTracker++;
                const isSelected = itemIndex === selectedIndex;
                return (
                  <button
                    key={node.code}
                    type="button"
                    className={`command-item${isSelected ? " is-selected" : ""}`}
                    onClick={() => executeItem({ type: "icd", data: node })}
                  >
                    <span className="command-item__icon">
                      <Icon name="icd" size={14} />
                    </span>
                    <span className="command-item__label">
                      <strong>{node.code}</strong> — {node.name_vi}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : null}

          {!flatItems.length ? (
            <div style={{ padding: "32px 16px", textAlign: "center", color: "var(--ink-soft)", fontSize: "13px" }}>
              Không tìm thấy kết quả phù hợp với “{query}”
            </div>
          ) : null}
        </div>

        <div className="command-palette__foot">
          <div className="command-palette__keys">
            <span>
              <kbd>↑</kbd> <kbd>↓</kbd> Di chuyển
            </span>
            <span>
              <kbd>↵</kbd> Chọn
            </span>
            <span>
              <kbd>Esc</kbd> Đóng
            </span>
          </div>
          <span>Clinical Scribe SOAP</span>
        </div>
      </div>
    </div>
  );
}
