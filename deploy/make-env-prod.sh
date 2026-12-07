#!/usr/bin/env bash
#
# Sinh .env.prod với bí mật ngẫu nhiên. Chạy TRÊN MÁY CHỦ, trong thư mục repo.
#
#   bash deploy/make-env-prod.sh 203.0.113.10.sslip.io      # domain tạm
#   bash deploy/make-env-prod.sh app.example.com         # domain thật
#
# Vì sao có script này thay vì "sao file mẫu rồi điền": ba bí mật phải là ngẫu
# nhiên, và gõ tay thì người ta đặt "password123". `src/config.py:114` chặn được
# khoá JWT mặc định nhưng KHÔNG chặn được khoá tự nghĩ ra mà yếu.
#
# Script KHÔNG tự đặt khoá API — nó hỏi, vì đó là thứ chỉ bạn mới có.

set -euo pipefail

DOMAIN="${1:-}"
OUT=".env.prod"

die() { printf '\n\033[31mLỖI: %s\033[0m\n' "$*" >&2; exit 1; }

[[ -n "$DOMAIN" ]] || die "thiếu tên miền.
  Dùng:  bash deploy/make-env-prod.sh <domain>
  Ví dụ: bash deploy/make-env-prod.sh 203.0.113.10.sslip.io"

[[ -f ".env.prod.example" ]] || die "chạy script này từ thư mục gốc của repo"

if [[ -f "$OUT" ]]; then
  read -r -p "$OUT đã tồn tại. Ghi đè? [y/N] " a
  [[ "$a" == "y" || "$a" == "Y" ]] || { echo "Đã huỷ."; exit 0; }
fi

# Domain dùng chung hậu tố với người khác thì PHẢI dùng Let's Encrypt staging.
#
# `sslip.io` và `nip.io` KHÔNG nằm trong Public Suffix List, nên Let's Encrypt coi
# cả `sslip.io` là MỘT domain đăng ký và hạn mức 50 chứng chỉ/tuần bị chia cho toàn
# thế giới. Xin bằng production gần như chắc chắn gặp
# "too many certificates already issued".
#
# `duckdns.org` thì CÓ trong danh sách đó nên mỗi subdomain có hạn mức riêng —
# dùng production được, và có chứng chỉ trình duyệt tin.
ACME_CA=""
CA_NOTE="Let's Encrypt production (chứng chỉ được trình duyệt tin)"
case "$DOMAIN" in
  *.sslip.io|*.nip.io)
    ACME_CA="https://acme-staging-v02.api.letsencrypt.org/directory"
    CA_NOTE="Let's Encrypt STAGING — trình duyệt sẽ cảnh báo, bấm qua là được.
       Bắt buộc dùng staging vì $DOMAIN dùng chung hạn mức với mọi người."
    ;;
esac

echo
echo "Tên miền : $DOMAIN"
echo "Chứng chỉ: $CA_NOTE"
echo
echo "Ba khoá dưới đây script tự sinh ngẫu nhiên. Còn lại phải hỏi bạn:"
echo

read -r -p "  ACME_EMAIL (Let's Encrypt báo chứng chỉ sắp hết hạn): " ACME_EMAIL
[[ -n "$ACME_EMAIL" ]] || die "ACME_EMAIL không được để trống"

# Bắt buộc: config/icd_retrieval.yaml dùng dense.backend=openrouter nên MỖI lần
# tra mã ICD đều gọi API này. Thiếu là tra ICD chết dù mọi thứ khác xanh.
read -r -p "  OPENROUTER_API_KEY (bắt buộc — tra ICD gọi mỗi truy vấn): " OPENROUTER_API_KEY
[[ -n "$OPENROUTER_API_KEY" ]] || die "OPENROUTER_API_KEY không được để trống"

read -r -p "  OPENAI_API_KEY (sinh SOAP; bỏ trống thì SOAP trả 503): " OPENAI_API_KEY

# Cả realtime preview và final file transcription/diarization dùng cùng khoá
# Gemini. Đây là phụ thuộc bắt buộc của module STT, không phải fallback AI-core.
read -r -p "  GEMINI_API_KEY (bắt buộc — realtime và final STT): " GEMINI_API_KEY
[[ -n "$GEMINI_API_KEY" ]] || die "GEMINI_API_KEY không được để trống"

# Bỏ trống nếu dùng thẳng api.openai.com. Đặt khi đi qua cổng trung gian tương
# thích OpenAI — dự án này đang dùng một cổng như vậy, và QUÊN biến này là triệu
# chứng khó đoán: khoá hợp lệ ở cổng trung gian nhưng api.openai.com từ chối, nên
# log chỉ hiện "KHÔNG GỌI ĐƯỢC" mà không nói vì sao.
read -r -p "  OPENAI_BASE_URL (bỏ trống = api.openai.com): " OPENAI_BASE_URL

JWT_SECRET_KEY=$(openssl rand -hex 32)
POSTGRES_PASSWORD=$(openssl rand -base64 32 | tr -d '/+=' | head -c 32)
AUDIT_HMAC_SECRET=$(openssl rand -hex 32)
SEED_PASSWORD=$(openssl rand -base64 18 | tr -d '/+=' | head -c 16)

umask 077        # file sinh ra đã là 600 ngay từ đầu, không có khe hở
cat > "$OUT" <<EOF
# Sinh bởi deploy/make-env-prod.sh — KHÔNG commit file này.
APP_DOMAIN=$DOMAIN
ACME_EMAIL=$ACME_EMAIL
ACME_CA=$ACME_CA

POSTGRES_DB=clinical_notes
POSTGRES_USER=clinical
POSTGRES_PASSWORD=$POSTGRES_PASSWORD

JWT_SECRET_KEY=$JWT_SECRET_KEY
AUDIT_HMAC_SECRET=$AUDIT_HMAC_SECRET
SEED_PASSWORD=$SEED_PASSWORD

LLM_PROVIDER=openai
OPENAI_API_KEY=$OPENAI_API_KEY
OPENAI_BASE_URL=$OPENAI_BASE_URL
OPENROUTER_API_KEY=$OPENROUTER_API_KEY
GEMINI_API_KEY=$GEMINI_API_KEY
GEMINI_BASE_URL=
GROQ_API_KEY=

LOG_LEVEL=INFO
GUARDRAIL_MODE=enforce
ACCESS_TOKEN_TTL_MINUTES=15
REFRESH_TOKEN_TTL_DAYS=7
LOGIN_MAX_FAILED_ATTEMPTS=5
LOGIN_LOCKOUT_MINUTES=5
EOF
chmod 600 "$OUT"

cat <<DONE

Đã tạo $OUT (chmod 600).

  MẬT KHẨU TÀI KHOẢN DEMO: $SEED_PASSWORD

Chép lại ngay — nó chỉ hiện MỘT LẦN ở đây. Đây là mật khẩu cho ba tài khoản do
scripts/seed_users.py tạo; cấp cho người dùng thử qua kênh riêng, đừng commit.
Mất thì chạy lại seed_users.py với SEED_PASSWORD khác.

Tiếp theo:
  docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
DONE
