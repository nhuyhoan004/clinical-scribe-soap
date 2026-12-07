/* app/(shell)/layout.tsx — vỏ ứng dụng.
 * ============================================================================
 *
 * Bốn ô lưới: logo | dải trên · điều hướng | nội dung. Logo nằm trong cùng dải
 * ngang với breadcrumb, đúng như ảnh tham chiếu.
 *
 * Đây cũng là cổng đăng nhập: chưa có phiên thì đá về /login. Kiểm tra ở phía
 * client vì token nằm trong localStorage (xem ghi chú ở `lib/api.ts`), nên không
 * dùng middleware được.
 */

"use client";

import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import Link from "next/link";
import { Icon } from "@/components/ui/Icon";
import { Chip } from "@/components/ui/primitives";
import { ActionMenu } from "@/components/ui/dropdown";
import { AccountDrawer } from "@/components/dialogs/AccountDrawer";
import { DeleteEncounterDialog } from "@/components/dialogs/DeleteEncounterDialog";
import { CommandPalette } from "@/components/ui/CommandPalette";
import { PAGE_PATHS, PAGE_TITLES, ROLE_LABELS } from "@/lib/constants";
import { encounterIdFromPath, pageKeyFromPath, type PageKey } from "@/lib/nav";
import { initials, shortId } from "@/lib/format";
import { patientLabel } from "@/lib/people";
import { closeLayers, openOverlay, toast } from "@/lib/overlay";
import { useAuth } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";

type NavItem = { key: PageKey; label: string; icon: string; count?: number | null };
type NavGroup = { label: string; items: NavItem[] };

const SIDEBAR_MIN_WIDTH = 208;
const SIDEBAR_DEFAULT_WIDTH = 224;
const SIDEBAR_MAX_WIDTH = 320;
const SIDEBAR_STORAGE_KEY = "soapy.sidebarWidth";

function clampSidebarWidth(value: number): number {
  return Math.min(SIDEBAR_MAX_WIDTH, Math.max(SIDEBAR_MIN_WIDTH, Math.round(value)));
}

export default function ShellLayout({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const { status, user, isAdmin } = useAuth();
  const { openEncounters, loadEncounters, loadDisclaimer, checkStatus, workspace, loadWorkspace } = useAppState();

  const [navOpen, setNavOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [sidebarWidth, setSidebarWidth] = useState(SIDEBAR_DEFAULT_WIDTH);
  const [resizingSidebar, setResizingSidebar] = useState(false);
  const sidebarWidthRef = useRef(SIDEBAR_DEFAULT_WIDTH);
  const canvasRef = useRef<HTMLElement>(null);
  const shellRef = useRef<HTMLDivElement>(null);

  const page = pageKeyFromPath(pathname);

  // Giữ độ rộng bác sĩ đã chọn giữa các lần mở ứng dụng. Giá trị luôn được
  // clamp để một localStorage cũ/hỏng không thể làm mất hẳn vùng nội dung.
  useEffect(() => {
    const stored = Number(window.localStorage.getItem(SIDEBAR_STORAGE_KEY));
    if (Number.isFinite(stored) && stored > 0) {
      const restored = clampSidebarWidth(stored);
      sidebarWidthRef.current = restored;
      setSidebarWidth(restored);
    }
  }, []);

  // Phím tắt toàn cục Ctrl+K mở Command Palette
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  // Chưa đăng nhập thì về màn hình đăng nhập.
  useEffect(() => {
    // Link Quick Tunnel mang `?apiBase=` để trỏ về backend tạm. Giữ query khi
    // đá về /login, nếu không trang đăng nhập mất địa chỉ tunnel rồi quay sang
    // API Render mặc định.
    if (status === "anon") {
      const target = pathname === "/" ? "/welcome" : `/login${window.location.search}`;
      router.replace(target);
    }
  }, [status, pathname, router]);

  // Vào được vỏ ứng dụng thì nạp những thứ mọi màn hình đều cần.
  useEffect(() => {
    if (status !== "ready") return;
    void loadEncounters();
    void loadDisclaimer();
    void checkStatus();
  }, [status, loadEncounters, loadDisclaimer, checkStatus]);

  // Đổi trang: đóng lớp phủ, thu ngăn kéo, cuộn nội dung về đầu và chuyển tiêu
  // điểm về vùng nội dung để người dùng bàn phím không bị lạc.
  useEffect(() => {
    closeLayers();
    setNavOpen(false);
    const canvas = canvasRef.current;
    if (!canvas) return;
    canvas.scrollTop = 0;
    canvas.focus({ preventScroll: true });
  }, [pathname]);

  // Ngăn kéo điều hướng phải đóng được bằng Escape, nếu không trên điện thoại nó
  // che mất chính nút đã mở nó.
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") setNavOpen(false);
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, []);

  if (status !== "ready" || !user) return null;

  /* ---- Cấu trúc điều hướng ------------------------------------------------- */

  // Ba nhóm có nhãn chữ hoa nhỏ, khớp bố cục sidebar của ảnh tham chiếu
  // (MANAGEMENT / FINANCE / ASSETS → LÂM SÀNG / TRỢ LÝ AI / HỆ THỐNG).
  const clinical: NavItem[] = [
    { key: "encounters", label: "Ca khám", icon: "encounters" },
    { key: "queue", label: "Việc cần làm", icon: "queue", count: openEncounters.length || null },
    { key: "icd", label: "Từ điển ICD", icon: "icd" },
  ];

  const system: NavItem[] = [{ key: "settings", label: "Hồ sơ & cài đặt", icon: "settings" }];
  if (isAdmin) {
    system.unshift(
      { key: "analytics", label: "Phân tích vận hành", icon: "chart" },
      { key: "audit", label: "Nhật ký kiểm toán", icon: "audit" },
      { key: "users", label: "Quản lý tài khoản", icon: "users" },
    );
  }

  const groups: NavGroup[] = [
    {
      label: "",
      items: [{ key: "overview", label: "Tổng quan", icon: "dashboard" }],
    },
    { label: "Lâm sàng", items: clinical },
    { label: "Hệ thống", items: system },
  ];

  const currentIcon =
    groups.flatMap((group) => group.items).find((item) => item.key === page)?.icon ||
    (page === "workspace" ? "encounters" : "dashboard");

  // Đuôi breadcrumb: TÊN bệnh nhân nếu đã tải được ca khám, chứ không phải UUID
  // rút gọn — nó là dòng chữ đầu tiên trên trang nên phải cho biết đang ở hồ sơ
  // của ai. Chưa tải xong thì mới lui về mã ca khám.
  const encounterId = encounterIdFromPath(pathname);
  const crumbTail =
    page === "workspace" && encounterId
      ? workspace?.id === encounterId && workspace.encounter
        ? patientLabel(workspace.encounter)
        : shortId(encounterId)
      : null;

  function go(key: PageKey) {
    router.push(PAGE_PATHS[key] ?? "/");
  }

  function resizeSidebar(clientX: number) {
    const shellLeft = shellRef.current?.getBoundingClientRect().left ?? 0;
    const nextWidth = clampSidebarWidth(clientX - shellLeft);
    sidebarWidthRef.current = nextWidth;
    setSidebarWidth(nextWidth);
    // Ghi ngay trong nhịp kéo để vẫn lưu được khi con trỏ được thả ngoài cửa
    // sổ (một số trình duyệt không gửi pointerup về separator trong trường hợp đó).
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(nextWidth));
  }

  function finishSidebarResize(event: ReactPointerEvent<HTMLDivElement>) {
    if (!resizingSidebar) return;
    event.currentTarget.releasePointerCapture(event.pointerId);
    setResizingSidebar(false);
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(sidebarWidthRef.current));
  }

  function handleSidebarKeyboard(event: ReactKeyboardEvent<HTMLDivElement>) {
    let nextWidth = sidebarWidth;
    if (event.key === "ArrowLeft") nextWidth -= 8;
    else if (event.key === "ArrowRight") nextWidth += 8;
    else if (event.key === "Home") nextWidth = SIDEBAR_MIN_WIDTH;
    else if (event.key === "End") nextWidth = SIDEBAR_MAX_WIDTH;
    else return;

    event.preventDefault();
    const clamped = clampSidebarWidth(nextWidth);
    sidebarWidthRef.current = clamped;
    setSidebarWidth(clamped);
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(clamped));
  }

  return (
    <>
      <div
        id="app"
        ref={shellRef}
        className={`shell${resizingSidebar ? " is-resizing-sidebar" : ""}`}
        style={{ "--sidebar-w": `${sidebarWidth}px` } as CSSProperties}
      >
        <header className="brand">
          <Link href="/" style={{ display: "flex", alignItems: "center", textDecoration: "none" }} title="Soapy — Trang chủ">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/logo-soapy.svg"
              alt="Soapy"
              className="brand__logo"
            />
          </Link>
          <button
            id="burger"
            className="brand__burger"
            type="button"
            aria-label="Mở điều hướng"
            aria-expanded={navOpen}
            onClick={() => setNavOpen((open) => !open)}
          >
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M3 6h18M3 12h18M3 18h18" />
            </svg>
          </button>
        </header>

        <div className="topbar">
          <nav id="crumbs" className="crumbs" aria-label="Đường dẫn">
            {page === "workspace" ? (
              <div style={{ display: "inline-flex", alignItems: "center", gap: "8px", flexWrap: "nowrap" }}>
                <Link
                  href="/encounters"
                  className="crumbs__link"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "5px",
                    textDecoration: "none",
                    color: "var(--ink-muted)",
                    fontSize: "13.5px",
                    fontWeight: 500,
                  }}
                  title="Quay lại danh sách ca khám"
                >
                  <Icon name="back" size={14} />
                  <span>Ca khám</span>
                </Link>
                <span className="crumbs__sep" style={{ color: "var(--hairline-strong, #cbd5e1)", margin: "0 2px" }}>/</span>
                <span className="crumbs__current" style={{ fontWeight: 700, fontSize: "16px", color: "var(--ink)" }}>
                  {crumbTail || (workspace?.encounter ? patientLabel(workspace.encounter) : "Ca khám")}
                </span>
                {workspace?.encounter?.status ? (
                  <Chip
                    label={workspace.encounter.status === "open" ? "Đang mở" : "Đã đóng"}
                    tone={workspace.encounter.status === "open" ? "ok" : ""}
                  />
                ) : null}

                {!isAdmin && workspace?.encounter ? (
                  <div style={{ marginLeft: "4px" }}>
                    <ActionMenu
                      title="Thao tác ca khám"
                      items={[
                        {
                          key: "refresh",
                          label: "Tải lại dữ liệu",
                          icon: "refresh",
                          onClick: () => void loadWorkspace(workspace.id, true),
                        },
                        {
                          key: "copy_id",
                          label: "Sao chép mã ca khám",
                          icon: "copy",
                          onClick: () => {
                            void navigator.clipboard?.writeText(workspace.id);
                            toast("Đã sao chép mã ca khám vào bộ nhớ tạm.");
                          },
                        },
                        {
                          key: "delete",
                          label: "Xoá ca khám",
                          sub: "Chỉ xoá khi chưa ký ghi chú",
                          icon: "trash",
                          tone: "danger",
                          onClick: () => openOverlay(<DeleteEncounterDialog />),
                        },
                      ]}
                    />
                  </div>
                ) : null}
              </div>
            ) : (
              <>
                <span className="crumbs__here">
                  <Icon name={currentIcon} size={15} />
                  <span>{PAGE_TITLES[page] || "—"}</span>
                </span>
                {crumbTail ? (
                  <>
                    <span className="crumbs__sep">›</span>
                    <span className="crumbs__tail">{crumbTail}</span>
                  </>
                ) : null}
              </>
            )}
          </nav>

          <div className="topbar__spacer"></div>

          <div className="topbar__actions">
            <button
              type="button"
              className="topbar__search"
              title="Tìm kiếm (Ctrl+K)"
              onClick={() => setCmdOpen(true)}
            >
              <Icon name="search" size={13} />
              <span>Tìm kiếm…</span>
              <kbd>Ctrl K</kbd>
            </button>

            <button
              id="account"
              className="account"
              type="button"
              aria-haspopup="menu"
              aria-expanded={false}
              onClick={() => openOverlay(<AccountDrawer />)}
            >
              <span id="user-initials" className="avatar" aria-hidden="true">
                {initials(user.display_name)}
              </span>
              {/* `{" "}` là cố ý: `.account__text` không phải flex nên hai span
                  nằm cùng dòng, và HTML cũ có một dấu cách giữa chúng do xuống
                  dòng trong index.html. JSX bỏ khoảng trắng đó, thiếu nó thì tên
                  và vai trò dính liền nhau. */}
              <span className="account__text">
                <span id="user-name" className="account__name">
                  {user.display_name}
                </span>{" "}
                <span id="user-role" className="account__role">
                  {ROLE_LABELS[user.role] || user.role}
                </span>
              </span>
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="#7a7a7a"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
          </div>
        </div>

        {/* Điều hướng bên. Số đếm trên mục "Việc cần làm" lấy từ dữ liệu thật. */}
        <nav id="nav" className={`nav${navOpen ? " is-open" : ""}`} aria-label="Điều hướng chính">
          <div id="nav-groups">
            {groups.map((group, index) => (
              <div className="nav__group" key={group.label || `group-${index}`}>
                {group.label ? <div className="nav__label">{group.label}</div> : null}
                {group.items.map((item) => (
                  <button
                    key={item.key}
                    className={`nav__item${page === item.key ? " is-active" : ""}`}
                    type="button"
                    aria-current={page === item.key ? "page" : undefined}
                    onClick={() => go(item.key)}
                  >
                    <Icon name={item.icon} size={17} />
                    <span>{item.label}</span>
                    {item.count ? <span className="nav__count">{String(item.count)}</span> : null}
                  </button>
                ))}
              </div>
            ))}
          </div>
        </nav>

        <div
          className="sidebar-resizer"
          role="separator"
          aria-label="Điều chỉnh độ rộng menu"
          aria-orientation="vertical"
          aria-valuemin={SIDEBAR_MIN_WIDTH}
          aria-valuemax={SIDEBAR_MAX_WIDTH}
          aria-valuenow={sidebarWidth}
          aria-valuetext={`${sidebarWidth} pixel`}
          tabIndex={0}
          title="Kéo để đổi độ rộng · Nhấp đúp để đặt lại"
          onPointerDown={(event) => {
            event.preventDefault();
            event.currentTarget.setPointerCapture(event.pointerId);
            setResizingSidebar(true);
          }}
          onPointerMove={(event) => {
            if (resizingSidebar) resizeSidebar(event.clientX);
          }}
          onPointerUp={finishSidebarResize}
          onPointerCancel={finishSidebarResize}
          onDoubleClick={() => {
            sidebarWidthRef.current = SIDEBAR_DEFAULT_WIDTH;
            setSidebarWidth(SIDEBAR_DEFAULT_WIDTH);
            window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(SIDEBAR_DEFAULT_WIDTH));
          }}
          onKeyDown={handleSidebarKeyboard}
        />

        {/* Bàn làm việc dùng bố cục khoá chiều cao: hai cột cao bằng nhau, mỗi cột
            tự cuộn. Các trang khác vẫn để cả trang cuộn như bình thường. */}
        <main
          id="canvas"
          className={`canvas${page === "workspace" ? " canvas--fill" : ""}`}
          tabIndex={-1}
          ref={canvasRef}
        >
          {children}
        </main>
      </div>

      {/* Màn che riêng của ngăn kéo điều hướng. Phải nằm NGOÀI `.shell` vì thẻ đó
          có `overflow: hidden` nên màn che đặt bên trong sẽ bị cắt. */}
      {navOpen ? <div id="nav-scrim" className="scrim" onClick={() => setNavOpen(false)} /> : null}

      <CommandPalette isOpen={cmdOpen} onClose={() => setCmdOpen(false)} />
    </>
  );
}
