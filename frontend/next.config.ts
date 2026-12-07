import type { NextConfig } from "next";

/**
 * Cấu hình Next.js.
 *
 * `output: "standalone"` để Dockerfile chỉ copy đúng phần cần chạy (server.js +
 * node_modules đã tỉa) thay vì cả cây node_modules — ảnh nhỏ và không phải cài
 * lại dependency ở tầng runtime.
 *
 * KHÔNG đặt địa chỉ API ở đây: nó được suy ra lúc chạy trong `lib/config.ts`
 * (`?apiBase` → `localStorage.apiBase` → mặc định theo hostname), nên cùng một
 * bản build dùng được cho localhost, quick tunnel và production.
 */
/**
 * Backend mà Next proxy tới. Mặc định là tên service trong mạng Docker.
 *
 * Đây là lời gọi máy-chủ-tới-máy-chủ, KHÔNG phải từ trình duyệt, nên `http` và
 * hostname nội bộ là đúng — không có mixed content, không ra Internet.
 */
const BACKEND_ORIGIN = process.env.BACKEND_ORIGIN?.replace(/\/+$/, "") || "http://backend:8000";

const nextConfig: NextConfig = {
  output: "standalone",

  /**
   * MỘT ORIGIN cho cả trang và API.
   *
   * Trước đây trang chạy ở tunnel A và gọi API ở tunnel B. Hệ quả gặp thật: máy
   * của người khác mở link là "Load failed", còn máy dev thì bình thường. Ba
   * nguyên nhân cùng nằm trong một kiến trúc:
   *
   *   1. Request khác origin -> phụ thuộc CORS_ORIGINS, mà biến đó phải đặt lại
   *      mỗi lần URL tunnel đổi, và bị reset sau mỗi `docker compose up`.
   *   2. Hai tên miền phải phân giải và thông được từ máy người xem — hai điểm
   *      hỏng độc lập thay vì một.
   *   3. Link chia sẻ mang `?apiBase=<tunnel B>`. App chat/email hay cắt query
   *      string, và khi mất nó thì frontend rơi về URL Render mặc định (chưa
   *      deploy) nên gọi đi đâu cũng chết.
   *
   * Proxy ở đây xoá cả ba: trình duyệt chỉ nói chuyện với đúng origin đang mở.
   */
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${BACKEND_ORIGIN}/api/v1/:path*` }];
  },

  // Cùng bộ header với bản tĩnh trước đây (vercel.json vẫn giữ bản của Vercel).
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
        ],
      },
    ];
  },
};

export default nextConfig;
