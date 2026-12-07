# ---- Stage 1: Build ----
FROM python:3.11-slim AS builder

WORKDIR /app

COPY requirements.txt .

# Final transcription, diarization and realtime preview all run through Gemini;
# the production image therefore has no local Torch or speaker-model runtime.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --prefix=/install \
    -r requirements.txt

# ---- Stage 2: Production ----
FROM python:3.11-slim

WORKDIR /app

# ReportLab uses Liberation Serif as the production-compatible Times New Roman
# fallback and keeps DejaVu available for robust Vietnamese glyph coverage.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core fonts-liberation2 \
    && rm -rf /var/lib/apt/lists/*

# Copy dependencies and console scripts into a neutral, world-readable prefix.
# This keeps uvicorn available after dropping privileges to appuser.
COPY --from=builder /install /usr/local

# Security: run as non-root user
RUN useradd -m appuser

# BL-012: điểm mount của volume `transcript_uploads`. Phải tạo và chown NGAY TRONG
# IMAGE: khi Docker khởi tạo một named volume rỗng, nó sao lại quyền của thư mục
# có trong image; không có thư mục này thì volume sinh ra thuộc root và `appuser`
# không ghi được — upload sẽ trả 503 "không ghi được thư mục lưu trữ".
RUN mkdir -p /var/lib/cna/transcript-uploads /home/appuser/.cache \
    && chown -R appuser:appuser /var/lib/cna /home/appuser/.cache

# Copy application code
COPY . .

# Create data directory with correct ownership.
#
# `data/icd10/index` phải có mặt ở đây dù .dockerignore loại nó ra khỏi build
# context: đó là điểm mount của volume `icd_index`, và Docker khởi tạo volume rỗng
# theo quyền của thư mục CÓ TRONG IMAGE. Thiếu nó thì volume thuộc root, `appuser`
# không dựng nổi `icd10_fts.db` và mọi lần tra ICD chết với
# "sqlite3.OperationalError: unable to open database file".
RUN mkdir -p /app/data/icd10/index && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# PaaS (Render, Fly, Cloud Run) tự chọn cổng rồi truyền vào bằng biến PORT —
# container bind cứng 8000 sẽ không nhận được request nào và health check của
# nền tảng fail vĩnh viễn. Dùng shell form để ${PORT} được nội suy lúc chạy;
# mặc định 8000 để docker-compose và tài liệu local không phải đổi gì.
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f\"http://localhost:{os.environ.get('PORT','8000')}/health\")" || exit 1

# --proxy-headers: trên Render/Cloudflare mọi request đến qua reverse proxy, nên
# `request.client.host` không có nó sẽ là địa chỉ của proxy — `audit_logs.ip_address`
# ghi lại cùng một IP cho mọi dòng và mất hết giá trị điều tra. FORWARDED_ALLOW_IPS
# khai báo peer nào được phép khai hộ IP thật; mặc định chỉ localhost để chạy local
# và docker-compose không tự nhiên tin một header ai cũng gửi được.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn src.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
