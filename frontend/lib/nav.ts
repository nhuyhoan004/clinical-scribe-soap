/* lib/nav.ts — suy ra màn hình hiện tại từ đường dẫn.
 * ============================================================================
 *
 * Bản tĩnh giữ màn hình hiện tại trong `state.page`. Ở Next.js nguồn sự thật là
 * URL, nên breadcrumb, icon và mục điều hướng đang sáng đều suy ra từ pathname —
 * không có state thứ hai để lệch nhau.
 */

export type PageKey =
  | "overview"
  | "encounters"
  | "workspace"
  | "queue"
  | "icd"
  | "analytics"
  | "audit"
  | "users"
  | "settings";

export function pageKeyFromPath(pathname: string): PageKey {
  if (pathname === "/") return "overview";
  if (pathname.startsWith("/encounters/")) return "workspace";
  if (pathname.startsWith("/encounters")) return "encounters";
  if (pathname.startsWith("/queue")) return "queue";
  if (pathname.startsWith("/icd")) return "icd";
  if (pathname.startsWith("/admin/analytics")) return "analytics";
  if (pathname.startsWith("/admin/audit")) return "audit";
  if (pathname.startsWith("/admin/users")) return "users";
  if (pathname.startsWith("/settings")) return "settings";
  return "overview";
}

/** Mã ca khám đang mở trong bàn làm việc, hoặc null nếu không ở bàn làm việc. */
export function encounterIdFromPath(pathname: string): string | null {
  const match = pathname.match(/^\/encounters\/([^/]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}
