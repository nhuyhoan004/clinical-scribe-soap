/* lib/config.ts — cấu hình runtime của frontend (BL-005).
 * ============================================================================
 *
 * Bản Next.js vẫn giải địa chỉ API lúc CHẠY, không nhúng lúc build. Lý do giữ
 * nguyên cách cũ: một bản build phải dùng được cho cả localhost, link demo
 * Cloudflare Quick Tunnel và production, mà `NEXT_PUBLIC_*` thì đóng cứng vào
 * bundle nên mỗi môi trường lại phải build lại.
 *
 * Đây không phải secret: URL API là công khai. Đừng đặt token hay khoá ở đây.
 *
 * Thứ tự ưu tiên:
 *   1. ?apiBase=<url>       — link demo tạm (Cloudflare Quick Tunnel), ưu tiên
 *                             cao nhất để người review chỉ cần mở link
 *   2. sessionStorage        — giữ URL tunnel sau khi router chuyển sang /login
 *   3. localStorage.apiBase  — ghi đè thủ công khi tự dựng môi trường khác
 *   4. mặc định              — local: cổng 8000; production: URL Render
 */

const LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]"];
const PRODUCTION_API = "https://clinical-scribe-soap-api.onrender.com/api/v1";

// Chỉ nhận override trỏ tới các domain này. Trang có ô nhập mật khẩu, nên một
// tham số ?apiBase= mở tự do đồng nghĩa với: ai gửi được link cho người review
// là hướng được form đăng nhập sang máy chủ của họ và thu mật khẩu. Hai hậu tố
// dưới đây phủ đúng hai thứ dự án thật sự dùng: quick tunnel để demo tạm, và
// Render cho production.
const ALLOWED_HOST_SUFFIXES = [".trycloudflare.com", ".onrender.com"];
const TUNNEL_API_STORAGE_KEY = "tunnelApiBase";

export type ApiConfig = {
  base: string;
  source: string;
  warning: string;
};

function normalize(rawValue: string): { base?: string; error?: string } {
  // Trả về { base } nếu hợp lệ, { error } nếu không. Không bao giờ ném.
  let url: URL;
  try {
    url = new URL(String(rawValue).trim());
  } catch {
    return { error: "không phải URL hợp lệ" };
  }
  if (url.protocol !== "https:") {
    // Trang demo chạy trên https; gọi http từ đó bị trình duyệt chặn vì mixed
    // content, nên chặn sớm ở đây để lỗi dễ hiểu hơn.
    return { error: "phải là https" };
  }
  const allowed = ALLOWED_HOST_SUFFIXES.some((suffix) => url.hostname.endsWith(suffix));
  if (!allowed) {
    return { error: `host không nằm trong danh sách cho phép (${ALLOWED_HOST_SUFFIXES.join(", ")})` };
  }

  // Chấp nhận cả "https://host" và "https://host/api/v1": chỉ thêm tiền tố khi
  // chưa có, để link chia sẻ không bị thành /api/v1/api/v1.
  let path = url.pathname.replace(/\/+$/, "");
  if (path === "" || path === "/") {
    path = "/api/v1";
  }
  return { base: `${url.origin}${path}` };
}

/**
 * Mặc định: CÙNG ORIGIN với trang đang mở.
 *
 * `next.config.ts` proxy `/api/v1/*` sang backend, nên trình duyệt không bao giờ
 * phải gọi sang một tên miền khác. Nhờ vậy không cần CORS, không cần `?apiBase`,
 * và link chia sẻ chỉ còn một URL — mất query string cũng vẫn chạy.
 *
 * Riêng localhost vẫn trỏ thẳng cổng 8000: khi chạy `npm run dev` thì không có
 * proxy của bản build, mà backend đã sẵn ở đó.
 */
function defaultBase(): string {
  if (LOCAL_HOSTS.includes(location.hostname)) {
    return `http://${location.hostname}:8000/api/v1`;
  }
  return `${location.origin}/api/v1`;
}

function resolve(): ApiConfig {
  const fromQuery = new URLSearchParams(location.search).get("apiBase");
  if (fromQuery) {
    const result = normalize(fromQuery);
    if (result.base) {
      // Router có thể đổi từ `/` sang `/login`; giữ API của Quick Tunnel trong
      // đúng session tab này để lần điều hướng sau không rơi về Render mặc định.
      sessionStorage.setItem(TUNNEL_API_STORAGE_KEY, result.base);
      return { base: result.base, source: "?apiBase", warning: "" };
    }
    // Bỏ qua giá trị sai và rơi về mặc định, KÈM cảnh báo hiện trên trang — im
    // lặng dùng mặc định là cách chắc chắn nhất để người review tưởng backend
    // hỏng trong khi thật ra link bị gõ sai.
    return {
      base: defaultBase(),
      source: "mặc định",
      warning: `Bỏ qua ?apiBase: ${result.error}`,
    };
  }

  const tunnelBase = sessionStorage.getItem(TUNNEL_API_STORAGE_KEY);
  if (tunnelBase) {
    const result = normalize(tunnelBase);
    if (result.base?.includes(".trycloudflare.com")) {
      return { base: result.base, source: "session tunnel", warning: "" };
    }
    sessionStorage.removeItem(TUNNEL_API_STORAGE_KEY);
  }

  const stored = localStorage.getItem("apiBase");
  if (stored) {
    return { base: stored, source: "localStorage.apiBase", warning: "" };
  }
  // Bỏ nhánh cảnh báo "link tunnel thiếu apiBase": giờ cùng origin là đường mặc
  // định ĐÚNG, nên thiếu `?apiBase` không còn là lỗi.
  return { base: defaultBase(), source: "cùng origin", warning: "" };
}

let cached: ApiConfig | null = null;

/**
 * Cấu hình API. Chỉ giải MỘT lần rồi ghi nhớ, đúng như `config.js` cũ chạy một
 * lần lúc nạp trang.
 *
 * Trên máy chủ (lúc Next.js dựng HTML) không có `location`/`localStorage`, nên
 * trả về mặc định production và KHÔNG ghi nhớ — mọi màn hình chỉ hiện sau khi
 * đã mount ở trình duyệt (xem `providers/AuthProvider.tsx`), nên giá trị dùng
 * thật luôn là giá trị giải ở phía client.
 */
export function apiConfig(): ApiConfig {
  if (typeof window === "undefined") {
    return { base: PRODUCTION_API, source: "mặc định", warning: "" };
  }
  if (!cached) cached = resolve();
  return cached;
}
