#!/usr/bin/env bash
# Demo công khai TẠM THỜI bằng Cloudflare Quick Tunnel.
#
# Đây KHÔNG phải bản deploy của BL-005. Dùng khi tổ chức GitHub còn chặn cài
# GitHub App nên Render/Vercel chưa kết nối được repo, mà vẫn cần một URL cho
# người khác mở thử. Không cần tài khoản Cloudflare, không tên miền, không tốn phí.
#
#   bash scripts/demo_tunnel.sh
#
# Script làm đúng 4 việc:
#   1. Dựng stack local (docker compose up -d) nếu chưa chạy.
#   2. Mở MỘT quick tunnel cho frontend (3000).
#   3. In ra link chia sẻ — chỉ một URL, không query string.
#
# Không còn tunnel cho backend và không còn bước cấu hình CORS: frontend tự proxy
# `/api/v1/*` sang backend trong mạng Docker (frontend/next.config.ts), nên trình
# duyệt chỉ nói chuyện với đúng một origin.
#
# Ctrl+C: đóng tunnel. Stack docker compose và dữ liệu Postgres KHÔNG bị xoá.
#
# Không ghi URL/log/secret vào repo: log tunnel nằm trong thư mục tạm của hệ
# thống (in đường dẫn ra cuối script).

set -euo pipefail

FRONTEND_PORT=3000
BACKEND_PORT=8000
URL_WAIT_SECONDS=45
HEALTH_WAIT_SECONDS=60

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/clinical-scribe-soap-tunnel.XXXXXX")"
FRONTEND_LOG="$LOG_DIR/frontend-tunnel.log"
FRONTEND_TUNNEL_PID=""
TUNNEL_COMPOSE_OVERRIDE="$LOG_DIR/compose.cors.yml"

# Danh sách file compose dùng cho bước tạo lại ở cuối script.
#
# Truyền `-f` tường minh làm compose BỎ danh sách mặc định, tức là bỏ luôn
# `docker-compose.override.yml`. Đó là lỗi thật: máy dev dùng override để trỏ
# `LLM_CONFIG_PATH` sang cấu hình LLM riêng (gemini / gpt-4o-mini), nên sau khi
# script tạo lại backend thì nó âm thầm quay về `config/llm.yaml` của repo —
# demo chạy bằng model khác model mà người dev vừa cấu hình, không có dấu hiệu gì.
# Nên phải liệt kê lại override nếu nó tồn tại, và thứ tự quan trọng: file tunnel
# đứng CUỐI để phần CORS của nó thắng.
COMPOSE_FILES=(-f docker-compose.yml)
if [ -f docker-compose.override.yml ]; then
  COMPOSE_FILES+=(-f docker-compose.override.yml)
fi

info() { printf '\033[36m[tunnel]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[tunnel]\033[0m %s\n' "$*" >&2; }
fail() { printf '\033[31m[tunnel]\033[0m %s\n' "$*" >&2; exit 1; }

# Chỉ dọn những thứ script này thật sự đã tạo. Nếu thoát sớm (thiếu cloudflared,
# stack không lên) thì KHÔNG được đụng vào container backend đang chạy của người
# dùng, và cũng không được in "đã đóng tunnel" khi chưa mở tunnel nào.
CORS_OVERRIDDEN=0
CLEANED_UP=0

cleanup() {
  local exit_code=$?
  local closed_any=0

  # Trap đăng ký cho cả INT/TERM và EXIT, nên khi nhận tín hiệu thì handler chạy
  # một lần cho tín hiệu rồi `exit` bên dưới lại kích hoạt EXIT -> chạy lần hai,
  # tạo lại container backend hai lần liên tiếp (lần thứ hai làm /health tắt
  # giữa lúc người dùng vừa được báo là đã dọn xong).
  if [ "$CLEANED_UP" = 1 ]; then
    return
  fi
  CLEANED_UP=1

  for pid in "$FRONTEND_TUNNEL_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
      closed_any=1
    fi
  done

  if [ "$closed_any" = 1 ]; then
    echo
    info "Đã đóng tunnel — các URL trycloudflare.com vừa rồi không còn dùng được."
  fi

  # Trả CORS về giá trị mặc định. Không truyền CORS_ORIGINS nữa thì compose lấy
  # lại giá trị trong .env (hoặc default trong docker-compose.yml).
  if [ "$CORS_OVERRIDDEN" = 1 ]; then
    info "Đang trả backend/frontend về cấu hình cục bộ..."
    env -u CORS_ORIGINS docker compose up -d --force-recreate --no-deps backend frontend >/dev/null 2>&1 ||
      warn "Không tạo lại được stack — chạy tay: docker compose up -d --force-recreate --no-deps backend frontend"
  fi

  if [ "$closed_any" = 1 ] || [ "$CORS_OVERRIDDEN" = 1 ]; then
    cat <<EOF

Còn chạy   : docker compose (postgres, backend, frontend) trên localhost — dữ liệu Postgres nguyên vẹn
Đã dừng    : quick tunnel + cấu hình CORS tạm cho tunnel
Muốn tắt hẳn: docker compose down        (thêm -v nếu muốn xoá cả dữ liệu Postgres)
Log tunnel  : $LOG_DIR  (ngoài repo, tự xoá khi khởi động lại máy)
EOF
  else
    rmdir "$LOG_DIR" 2>/dev/null || true
  fi
  exit "$exit_code"
}
trap cleanup EXIT INT TERM

# --- 1. Kiểm tra công cụ -----------------------------------------------------

if ! command -v cloudflared >/dev/null 2>&1; then
  cat >&2 <<'EOF'
[tunnel] Chưa có cloudflared. Script KHÔNG tự cài phần mềm.

Cài trên macOS:

    brew install cloudflared

(Linux: xem https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
 Windows: winget install --id Cloudflare.cloudflared)

Cài xong chạy lại: bash scripts/demo_tunnel.sh
EOF
  exit 1
fi
info "cloudflared: $(cloudflared --version 2>&1 | head -1)"

command -v docker >/dev/null 2>&1 || fail "Chưa có docker."
docker info >/dev/null 2>&1 || fail "Docker daemon chưa chạy — mở Docker Desktop trước."

# --- 2. Dựng stack local -----------------------------------------------------

info "docker compose up -d ..."
docker compose up -d

info "Chờ backend /health ..."
for _ in $(seq 1 "$HEALTH_WAIT_SECONDS"); do
  if curl -fsS --max-time 3 "http://localhost:$BACKEND_PORT/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl -fsS --max-time 5 "http://localhost:$BACKEND_PORT/health" >/dev/null ||
  fail "Backend không phản hồi ở localhost:$BACKEND_PORT. Xem: docker compose logs backend"

# Frontend cũng phải ĐỢI, không kiểm một lần rồi bỏ.
#
# Trước đây chỗ này gọi curl đúng một lần: `docker compose up -d` trả về ngay khi
# container "Started", nhưng Next.js standalone còn mất vài giây nữa mới listen —
# nên script chết ở đây kèm câu "Frontend không phản hồi" trong khi frontend hoàn
# toàn bình thường, chỉ là chưa kịp mở cổng. Dùng cùng vòng lặp như backend.
info "Chờ frontend ..."
for _ in $(seq 1 "$HEALTH_WAIT_SECONDS"); do
  if curl -fsS --max-time 3 -o /dev/null "http://localhost:$FRONTEND_PORT/" 2>/dev/null; then
    break
  fi
  sleep 1
done
curl -fsS --max-time 5 -o /dev/null "http://localhost:$FRONTEND_PORT/" ||
  fail "Frontend không phản hồi ở localhost:$FRONTEND_PORT sau ${HEALTH_WAIT_SECONDS}s. Xem: docker compose logs frontend"
info "Stack local OK."

# --- 3. Mở 2 quick tunnel ----------------------------------------------------

start_tunnel() {
  # $1 = cổng local, $2 = file log, $3 = TÊN biến để nhận PID.
  #
  # Gán PID qua tên biến chứ không in ra stdout: gọi hàm bằng $(...) sẽ chạy nó
  # trong subshell, nên cloudflared là con của subshell đó, không phải của shell
  # chính. Hệ quả: `wait` ở cuối script báo "pid … is not a child of this shell"
  # rồi trả về ngay, trap EXIT chạy và đóng cả hai tunnel đúng lúc vừa in URL ra.
  local port="$1" log_file="$2" pid_var="$3"
  cloudflared tunnel --url "http://localhost:$port" --no-autoupdate >"$log_file" 2>&1 &
  printf -v "$pid_var" '%s' "$!"
}

wait_for_url() {
  # $1 = file log, $2 = tên hiển thị, $3 = PID của cloudflared.
  # In ra URL https://….trycloudflare.com được Cloudflare cấp.
  local log_file="$1" label="$2" pid="$3" url=""
  for _ in $(seq 1 "$URL_WAIT_SECONDS"); do
    # Loại api.trycloudflare.com: đó là endpoint API của Cloudflare, KHÔNG phải
    # URL được cấp. Nó xuất hiện ngay trong dòng lỗi khi đăng ký tunnel thất bại
    # ("failed to request quick Tunnel: Post \"https://api.trycloudflare.com/tunnel\""),
    # nên nếu khớp nó thì script in ra một URL rác như thể đã thành công.
    url="$(
      grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$log_file" 2>/dev/null |
        grep -vx 'https://api.trycloudflare.com' | head -1 || true
    )"
    [ -n "$url" ] && { echo "$url"; return 0; }

    # cloudflared chết giữa đường (Cloudflare timeout, mạng lỗi) thì đợi tiếp
    # cho hết 45s là vô nghĩa — báo ngay kèm lý do trong log.
    if ! kill -0 "$pid" 2>/dev/null; then
      warn "cloudflared cho $label đã thoát sớm. Cuối log ($log_file):"
      tail -5 "$log_file" >&2
      return 1
    fi
    sleep 1
  done
  warn "Không lấy được URL tunnel cho $label sau ${URL_WAIT_SECONDS}s. Log: $log_file"
  return 1
}

# CHỈ MỘT TUNNEL — cho frontend.
#
# Trước đây script mở hai tunnel (frontend + backend) rồi tạo lại container backend
# với CORS_ORIGINS = origin tunnel frontend. Bỏ hết phần đó vì frontend giờ tự proxy
# `/api/v1/*` sang backend trong mạng Docker (xem frontend/next.config.ts), nên
# trình duyệt chỉ nói chuyện với đúng một origin.
#
# Ba thứ hay vỡ đã mất theo:
#   • CORS_ORIGINS phải đặt lại mỗi lần URL tunnel đổi, và bị reset sau mỗi
#     `docker compose up` (frontend depends_on backend nên nó kéo backend theo).
#   • Tunnel thứ hai là điểm hỏng độc lập; máy người xem phải phân giải được cả
#     hai tên miền.
#   • Link phải mang `?apiBase=`; app chat/email cắt query string là link chết.
info "Mở tunnel cho frontend (cổng $FRONTEND_PORT) ..."
start_tunnel "$FRONTEND_PORT" "$FRONTEND_LOG" FRONTEND_TUNNEL_PID
FRONTEND_URL="$(wait_for_url "$FRONTEND_LOG" frontend "$FRONTEND_TUNNEL_PID")" ||
  fail "Tunnel frontend thất bại. Quick Tunnel có lúc timeout — thử chạy lại script."

# URL-encode địa chỉ API để nhét vào query string.
# Link chia sẻ chỉ còn URL frontend: API đi cùng origin qua proxy của Next.
SHARE_URL="$FRONTEND_URL"

cat <<EOF

────────────────────────────────────────────────────────────────────────────
  LINK CHIA SẺ (gửi cái này — chỉ cần mở, không cần sửa gì, không có query string)

    $SHARE_URL

  Chỉ MỘT tên miền công khai. API đi cùng origin qua proxy của Next
  ($SHARE_URL/api/v1/...), nên không cần CORS và link không thể mất tham số.
────────────────────────────────────────────────────────────────────────────

Kiểm tra nhanh (mở terminal khác):

  curl -fsS http://localhost:8000/health                                   # backend nội bộ
  curl -sS -o /dev/null -w '%{http_code}\n' $SHARE_URL/api/v1/encounters   # mong đợi 401 qua proxy

Chưa có tài khoản demo trong DB local thì chạy:

  docker compose exec backend python -m scripts.seed_users

Swagger UI không ra công khai nữa (chỉ /api/v1 được proxy): mở
http://localhost:8000/docs trên máy này.

URL trên là tạm và ngẫu nhiên mỗi lần chạy; đừng commit vào repo.
Nhấn Ctrl+C để đóng tunnel.

EOF

# Giữ script sống cho tới khi người dùng Ctrl+C (trap sẽ dọn).
# Chỉ còn MỘT tunnel. Trước đây dòng này chờ cả hai PID; sau khi bỏ tunnel backend
# thì đối số đầu là chuỗi rỗng, `wait` báo "not a pid or valid job spec" và THOÁT
# NGAY — trap dọn chạy, tunnel đóng đúng lúc vừa in link ra.
wait "$FRONTEND_TUNNEL_PID"
