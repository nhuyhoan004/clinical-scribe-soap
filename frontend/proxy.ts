import { NextRequest, NextResponse } from "next/server";

/**
 * Quick Tunnel cấp hai hostname ngẫu nhiên: một cho giao diện, một cho API.
 * Người nhận link thường mở thẳng `/login`, hoặc ứng dụng chat bỏ query string
 * khi preview link. Backend URL được script tunnel truyền lúc chạy, nên ở đây
 * tự gắn lại `apiBase` trước khi React boot; không phụ thuộc localStorage của
 * máy đã mở tunnel.
 */
export function proxy(request: NextRequest) {
  const apiBase = process.env.DEMO_API_BASE;
  if (!apiBase || request.nextUrl.searchParams.has("apiBase")) return NextResponse.next();

  const url = request.nextUrl.clone();
  url.searchParams.set("apiBase", apiBase);
  return NextResponse.redirect(url);
}

export const config = {
  matcher: ["/", "/login", "/encounters/:path*", "/queue", "/admin/:path*", "/settings"],
};
