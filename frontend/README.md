# Frontend

Giao diện web của Clinical Scribe SOAP: **Next.js 16 (App Router) + React 19 +
TypeScript**. Không dùng thư viện UI hay component library nào — toàn bộ thành
phần tự dựng trên đúng bộ design token trong `app/globals.css`.

Trước đây đây là bộ HTML/CSS/JS tĩnh không build. Bản này viết lại thành React
component nhưng **giữ nguyên giao diện**: `app/globals.css` là bản sao từng dòng
của `styles.css` cũ, và mọi component render đúng cấu trúc DOM cùng tên class như
trước, nên hình thức không đổi.

## Cấu trúc

| Đường dẫn | Vai trò |
|---|---|
| `app/layout.tsx` | Khung HTML: meta, font Manrope, favicon SVG inline, cây provider |
| `app/globals.css` | Design token trong `:root` + toàn bộ thành phần. **Bản sao nguyên văn của `styles.css` cũ** |
| `app/login/page.tsx` | Màn hình đăng nhập (không có vỏ ứng dụng) |
| `app/(shell)/layout.tsx` | Vỏ ứng dụng: logo, breadcrumb, thanh bên, vùng `.canvas`. Cũng là cổng đăng nhập |
| `app/(shell)/…/page.tsx` | Sáu màn hình: Tổng quan, Ca khám, Bàn làm việc, Việc cần làm, Kiểm toán, Cài đặt |
| `components/ui/` | Thư viện thành phần dùng chung (card, table, chart, drawer, toast…) — port của `ui.js` |
| `components/screens/` | Khối riêng của từng màn hình, gồm 5 panel của bàn làm việc |
| `components/dialogs/` | Hộp thoại: tạo ca khám (kèm đọc chính tả), ký ghi chú, ngăn kéo tài khoản |
| `lib/config.ts` | **Nguồn duy nhất** của địa chỉ API (`?apiBase` → `localStorage.apiBase` → mặc định) |
| `lib/api.ts` | Lớp gọi backend thật: đăng nhập, xoay refresh token, thử lại sau 401, đăng xuất |
| `lib/mock.ts` | **Dữ liệu mẫu** cho các tính năng chưa có API. Không phải dữ liệu bệnh nhân thật |
| `lib/overlay.ts` | Trạng thái lớp phủ + toast, để ngoài React (xem ghi chú trong file) |
| `providers/` | `AuthProvider` (phiên đăng nhập) và `AppStateProvider` (dữ liệu, các lệnh nạp) |

**Đường dẫn:** mỗi màn hình có URL riêng — `/`, `/encounters`,
`/encounters/{id}` (bàn làm việc, thêm `?tab=` để mở thẳng một mục), `/queue`,
`/audit`, `/settings`, `/login`. Bản tĩnh trước đây giữ màn hình hiện tại trong
`state.page` nên không chia sẻ được link và tải lại là về trang đầu.

**Bố cục:** toàn bộ ứng dụng nằm trong một khung bo góc nổi trên nền xanh nhạt có
quầng sáng. Thanh bên và thanh trên nằm *bên trong* khung; chỉ vùng `.canvas`
cuộn. Dưới 64rem khung tràn viền, thanh bên thu vào ngăn kéo và trang cuộn bình
thường.

**Kết xuất:** mọi màn hình đều là client component và chỉ hiện sau khi mount ở
trình duyệt. Lý do: phiên đăng nhập nằm trong `localStorage` (xem `lib/api.ts`),
nên máy chủ không biết người dùng là ai — dựng sẵn HTML chỉ tạo ra một màn hình
nháy sai rồi bị thay. Đây cũng đúng hành vi bản tĩnh: cả hai màn hình để `hidden`
cho tới khi kiểm tra xong phiên.

## Dữ liệu thật và dữ liệu mẫu

Giao diện được dựng đầy đủ cho cả những tính năng backend chưa làm xong. Mọi khối
chạy bằng dữ liệu mẫu đều mang nhãn **“Demo UI — API integration pending”**; thao
tác trên các khối đó chỉ đổi state trong bộ nhớ, không gọi API và mất khi tải lại
trang.

| Màn hình | Nguồn dữ liệu |
|---|---|
| Đăng nhập / đăng xuất / refresh | **API thật** — `/auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/me` |
| Tổng quan (số liệu, biểu đồ, ca tồn lâu) | **API thật** — tổng hợp tại client từ `GET /encounters` |
| Ca khám (danh sách, lọc, tìm, phân trang) | **API thật** — `GET /encounters` |
| Ca khám mới / đóng / mở lại | **API thật** — `POST /encounters`, `PATCH /encounters/{id}` |
| Việc cần làm | **API thật** — suy ra từ ca khám còn `open` trong `GET /encounters` |
| Bàn làm việc · Tóm tắt | **API thật** — `GET /encounters/{id}` |
| Bàn làm việc · Bản ghi | **API thật** — `GET /encounters/{id}/transcripts`, `GET /transcripts/{id}`, `POST /encounters/{id}/transcripts` |
| Bàn làm việc · Soạn ghi chú (sinh nháp) | **API thật** — `POST /encounters/{id}/soap-draft`. **Lưu thì chưa nối**: thiếu route tra `note_id` theo ca khám |
| Bàn làm việc · Mã ICD | **API thật** — gợi ý do workflow tra ra trong cùng lời gọi soap-draft |
| Bàn làm việc · Phiên bản | **Chưa có** — cần `GET /notes/{id}/versions` |
| Trợ lý ghi chú | **API thật** — `POST /chat` (LangGraph agent) |
| Nhật ký kiểm toán (admin) | **API thật** — `GET /audit-logs` |
| Hồ sơ | **API thật** — `GET /auth/me`; chẩn đoán kết nối dùng `GET /status` |
| Tuỳ chọn trợ lý, biểu mẫu ký duyệt | **Dữ liệu mẫu / nguyên mẫu** (`lib/mock.ts`) |

## Chạy cục bộ

Toàn bộ trong Docker:

```bash
docker compose up --build -d          # http://localhost:3000
docker compose exec backend python -m alembic upgrade head
docker compose exec backend python -m scripts.seed_users
```

Sửa giao diện và thấy ngay (nhanh hơn hẳn so với build lại image):

```bash
docker compose up -d postgres backend   # chỉ backend trong Docker
cd frontend && npm install && npm run dev
```

Lệnh khác:

```bash
npm run build       # build production (chính lệnh Dockerfile dùng)
npm run start       # chạy bản đã build
npm run typecheck   # tsc --noEmit
```

Trỏ tạm sang môi trường khác mà không sửa file: mở DevTools console và chạy
`localStorage.setItem('apiBase', 'https://…/api/v1')`, hoặc mở link kèm
`?apiBase=` (chỉ chấp nhận host trong danh sách cho phép ở `lib/config.ts`).

## Triển khai

* **Docker/Compose** — `Dockerfile` ba tầng, image cuối chỉ có Node + output
  `standalone` của Next.js, chạy `node server.js` ở cổng 3000.
* **Vercel** — `vercel.json` khai báo `framework: nextjs`; Vercel tự chạy
  `next build`, không cần cấu hình output.

Địa chỉ API **không** nhúng lúc build, nên một bản build dùng được cho localhost,
link demo Cloudflare Quick Tunnel và production.
