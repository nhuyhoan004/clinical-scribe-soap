/* app/layout.tsx — khung HTML của toàn site.
 * ============================================================================
 *
 * Giữ đúng phần <head> của `index.html` cũ: cùng bộ meta, cùng font Manrope nạp
 * từ Google Fonts, cùng favicon SVG dựng inline. Cố ý KHÔNG chuyển sang
 * `next/font`: nó sinh ra một tên font băm (`__Manrope_xxxx`) nên `globals.css`
 * sẽ phải sửa theo, mà bộ CSS đó được giữ nguyên từng dòng để giao diện không
 * lệch một pixel nào.
 */

import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Providers } from "@/components/Providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "Soapy — Trợ lý ghi chú lâm sàng",
  description: "Soapy — Trợ lý soạn và ký ghi chú lâm sàng thông minh bằng AI.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  colorScheme: "light",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="vi">
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link
          href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@500&family=Fraunces:wght@600&family=Space+Grotesk:wght@600&family=DM+Serif+Display&family=JetBrains+Mono:wght@600&family=Manrope:wght@400;500;600;700&display=swap"
          rel="stylesheet"
        />
        {/* Favicon SVG chính thức của Soapy */}
        <link rel="icon" href="/logo-soapy.svg" type="image/svg+xml" />
      </head>

      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
