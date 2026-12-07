# Clinical Scribe SOAP

> Từ hội thoại khám bệnh tiếng Việt → bản nháp SOAP + gợi ý mã ICD-10, mọi dữ kiện truy vết được về transcript gốc; bác sĩ là người xem xét và ký duyệt cuối cùng.

**Tính năng chính**

- 🎙️ Ghi âm / tải tệp / dán transcript; chuẩn hoá và tự nhận diện người nói
- 🧠 Workflow LangGraph trích xuất dữ kiện lâm sàng theo hướng evidence-first, dựng SOAP có kiểm soát
- 🏷️ Gợi ý mã ICD-10 tiếng Việt bằng retrieval (lexical + dense) kèm điều kiện đủ bằng chứng
- ✅ Kiểm tra completeness, guardrails và checklist human-in-the-loop trước khi ký
- 🔐 Phân quyền bác sĩ / admin, JWT, audit log

> Trạng thái AI core: workflow LangGraph chuẩn đã thay thế skeleton Sprint 1; mọi đầu ra vẫn cần bác sĩ duyệt.

### Tài khoản demo

| Vai trò | Email | Quyền |
|---|---|---|
| Bác sĩ (clinician) | `bs.an@clinic.example` | Tạo/xem ca khám **của chính mình**; không đọc được ca khám của bác sĩ khác (403) |
| Quản trị (admin) | `admin@clinic.example` | Tạo tài khoản, xem metadata; **không** đọc nội dung bệnh án |

**Mật khẩu không nằm trong repo.** Nó được đặt bằng secret `SEED_PASSWORD` trên
GitHub và cấp cho người dùng thử qua kênh riêng. Tài khoản thứ ba `bs.binh@clinic.example` (clinician) tồn tại để
minh hoạ việc chặn truy cập chéo hồ sơ giữa hai bác sĩ.

Toàn bộ dữ liệu trên môi trường demo là **dữ liệu giả lập** — xem
[`data/mock_data/DATA_DISCLAIMER.md`](data/mock_data/DATA_DISCLAIMER.md).

### Deploy tự động

Push vào `main` → workflow **CI** (`.github/workflows/ci.yml`) chạy lint, test
backend trên Postgres + pgvector, build frontend và quét Trivy. **Chỉ khi CI
xanh** thì workflow **Deploy** (`.github/workflows/deploy.yml`) mới đẩy đúng
commit đó lên máy app qua SSH, build lại stack Docker và chạy smoke test.
PR và các nhánh khác chỉ chạy CI, không deploy.

Variable/secret cần đặt trên GitHub và cách dựng hạ tầng:
[`docs/architecture/devops-aws.md`](docs/architecture/devops-aws.md).

### Demo tạm bằng Cloudflare Quick Tunnel

Dùng khi tổ chức GitHub còn chặn cài GitHub App nên Render/Vercel chưa kết nối
được repo, mà vẫn cần một URL công khai cho người khác mở thử. **Đây không phải
bản deploy của BL-005** — tunnel chỉ sống trong lúc script còn chạy.

```bash
brew install cloudflared          # một lần; script KHÔNG tự cài
bash scripts/demo_tunnel.sh
```

Script dựng `docker compose up -d`, mở 2 quick tunnel (frontend 3000, backend
8000), tạo lại container backend với `CORS_ORIGINS` = origin tunnel frontend,
rồi in ra **một link chia sẻ duy nhất**:

```
https://<ngẫu nhiên>.trycloudflare.com/?apiBase=https%3A%2F%2F<ngẫu nhiên>.trycloudflare.com%2Fapi%2Fv1
```

Người review chỉ cần mở link — không phải mở DevTools, không phải sửa
`localStorage`. Tham số `?apiBase` chỉ nhận URL **https** thuộc
`*.trycloudflare.com` hoặc `*.onrender.com` (trang có ô nhập mật khẩu, nên
không để ai trỏ form đăng nhập sang máy chủ lạ được); giá trị sai bị bỏ qua và
hiện cảnh báo ngay trên trang. Địa chỉ API đang dùng luôn được in ở panel
"Nhật ký request".

Ctrl+C để dừng: đóng cả 2 tunnel và trả `CORS_ORIGINS` về giá trị trong `.env`.
Stack `docker compose` và dữ liệu Postgres **không** bị xoá.

> URL tunnel là ngẫu nhiên mỗi lần chạy và **không được commit**. Log của
> tunnel nằm trong thư mục tạm của hệ thống, ngoài repo.

#### Cập nhật code rồi chia sẻ lại

Mỗi lần có thay đổi, build lại đúng service đã sửa trước khi mở tunnel. Dữ liệu
demo trong Postgres được giữ nguyên qua các lệnh dưới đây.

```bash
# Sửa cả frontend và backend, hoặc không chắc phần nào thay đổi
docker compose up -d --build

# Dựng/resume semantic index ICD-10 trong PostgreSQL. Lần đầu hoặc khi còn thiếu
# vector, indexer gọi OpenRouter; chỉ thoát ngay khi cùng fingerprint đã hoàn tất.
docker compose --env-file .env --profile icd10-indexing run --rm icd10-indexer

# Chỉ sửa giao diện Next.js
docker compose up -d --build frontend

# Chỉ sửa FastAPI / workflow / seed script
docker compose up -d --build backend

docker compose ps
curl --fail http://localhost:8000/health
```

Nếu tunnel cũ đang chạy, quay lại terminal đang chạy `bash
scripts/demo_tunnel.sh` và nhấn `Ctrl+C`. Sau đó chạy lại:

```bash
bash scripts/demo_tunnel.sh
```

Chờ script in dòng **LINK CHIA SẺ** rồi gửi link đó cho người dùng thử. Quick
Tunnel tạo hostname mới sau mỗi lần chạy, vì vậy link cũ không còn dùng được.
Script tự tạo CORS tạm và truyền backend URL vào frontend; người nhận vẫn vào
được nếu app chat/email cắt query string hoặc họ mở thẳng `/login`. Khi dừng,
script trả cả backend và frontend về cấu hình cục bộ; không cần sửa `.env` hay
DevTools.

## BL-001: nền tảng phát triển

BL-001 tạo môi trường để các thành viên làm song song, PR không đạt kiểm tra không được merge vào `main`.

- GitHub Actions chạy Ruff, pytest và build frontend cho mọi PR vào `main`.
- Cấu trúc monorepo phân tách backend, frontend, agent và data.
- `.env.example` và `.gitignore` bảo vệ secrets/dữ liệu cục bộ.

## AI core lâm sàng

LangGraph chuẩn nhận transcript tiếng Việt, chuẩn hóa speaker, gọi LLM một lần để trích xuất
`ClinicalEvent` theo hướng evidence-first, kiểm tra completeness native trên event, dựng SOAP skeleton
xác định rồi gọi LLM diễn đạt có kiểm soát, đánh giá điều kiện ICD và tạo gói chờ bác sĩ duyệt.

Python sở hữu event/fact ID, source span, semantic guard, SOAP skeleton/template, ICD eligibility,
routing và warning. LLM xác định event/quote/nhãn ngữ nghĩa và chỉ diễn đạt SOAP từ accepted facts;
SOAP fallback về bản extractive nếu provider hoặc output không hợp lệ. Mỗi fact phải truy vết được về
transcript gốc; Assessment/Plan phải đến từ lượt nói bác sĩ.

Kiến trúc và hướng dẫn kiểm thử hiện hành nằm tại
[`docs/ai-integration/ARCHITECTURE.md`](docs/ai-integration/ARCHITECTURE.md) và
[`docs/ai-integration/SELF_TEST_GUIDE.md`](docs/ai-integration/SELF_TEST_GUIDE.md).

## ⚡ Quick Start

### Bước 1: Clone

```bash
git clone <repo-url> clinical-scribe-soap
cd clinical-scribe-soap
```

### Bước 2: Setup môi trường backend

```bash
# Tạo virtual environment
python3.11 -m venv .venv
source .venv/bin/activate

# Cài dependencies
pip install -r requirements.txt

# Cấu hình API keys
cp .env.example .env
# Mở .env và thêm OPENAI_API_KEY của bạn
```

### Bước 3: Chạy server

```bash
# Chạy FastAPI backend
uvicorn src.main:app --reload --port 8000

# Mở Swagger UI
# http://localhost:8000/docs
```

### Chạy toàn bộ stack bằng Docker

`docker compose` khởi động PostgreSQL 16 kèm pgvector, FastAPI backend và
frontend scaffold. Database dùng named volume `postgres_data`; không dùng
`docker compose down -v` nếu muốn giữ dữ liệu.

```bash
docker compose up --build -d
docker compose ps
curl --fail http://localhost:8000/health
# Frontend: http://localhost:3000
docker compose down
```

### Dựng dữ liệu demo MVP

```bash
docker compose exec backend python -m alembic upgrade head
docker compose exec backend python -m scripts.seed_users   # 2 bác sĩ + 1 admin
docker compose exec backend python -m scripts.seed_demo    # bệnh nhân + ca khám + bản ghi
```

`seed_demo` dựng 4 ca MVP: một ca **chưa có bản ghi** (mở ra là thấy màn ghi âm /
tải tệp / dán) và ba ca mở có transcript khác nhau (hô hấp, tiêu hoá, tăng huyết
áp). Vì mỗi transcript riêng, SOAP/ICD sinh ra phải đúng với từng case. Chạy lại
nhiều lần không nhân đôi dữ liệu.

Bản ghi mẫu cố ý **không có nhãn** `Bác sĩ:` / `Bệnh nhân:` — đúng như bản ghi thật do
đọc chính tả hay dán từ nơi khác — để thấy bộ chuẩn hoá tự nhận diện người nói.

**Dọn ca khám thử nghiệm trước khi demo.** DB dev tích lại hàng chục ca khám tạo bằng
curl và bằng seed script cũ (`BN-DEMO-*`), làm 4 bệnh nhân thật lẫn trong đó:

```bash
docker compose exec backend python -m scripts.prune_test_encounters        # chạy thử
docker compose exec backend python -m scripts.prune_test_encounters --yes  # xoá thật
```

Ca khám **đã có note thì không xoá được** — `audit_logs.note_id` là FK `ON DELETE
RESTRICT`, dấu vết kiểm toán được thiết kế để không xoá được. Script bỏ qua và báo
lại chứ không tắt constraint.

**Đường demo đầy đủ** (đăng nhập `bs.an@clinic.example`):

| Bước | Ở đâu | Thấy gì |
|---|---|---|
| 0. Tạo ca khám *(không bắt buộc)* | trang **Ca khám** → **Ca khám mới** | Bệnh nhân **chọn từ danh sách** (`GET /patients`), không gõ UUID. Dán được hội thoại và tải tệp ngay trong hộp thoại |
| 1. Nhập bản ghi | Ca khám *Phạm Thị Lan* → tab **Bản ghi** | Ghi âm, tải tệp `.txt/.md/.docx`, hoặc dán. Dán được cả một khối liền không xuống dòng |
| 2. Tách lượt thoại | ngay sau khi lưu | Hội thoại tách thành lượt BS/BN kèm chip *"Nhãn người nói do máy suy ra"* |
| 3. Sinh bản nháp | Ca khám *Trần Văn Dũng* → tab **Soạn ghi chú** → **Sinh bản nháp từ bản ghi** | SOAP do LLM viết, **lưu ngay trên máy chủ**; kèm checklist dữ kiện cần kiểm |
| 4. Sửa và lưu | cùng tab | Sửa từng khối rồi **Lưu bản nháp** → `PATCH /notes/{id}`. Chưa lưu thì có chip *"Có sửa chưa lưu"* |
| 4b. Tải lại trang | F5 rồi mở lại ca khám | Bản nháp, checklist và mã ICD trở lại — giao diện đọc `GET /encounters/{id}/notes` |
| 5. Duyệt mã ICD | tab **Mã ICD** | Chỉ chấp nhận mã phù hợp; mã không chọn mặc định bị bỏ khi ký |
| 6. Ký duyệt | **Ký ghi chú** | Máy chủ kiểm checklist, bỏ các mã ICD chưa chọn rồi ký và ghi một phiên bản |
| 7. Hỏi trợ lý | cột phải | `POST /chat` — agent trả lời theo bối cảnh ca khám |

**Demo bằng `bs.an@clinic.example`.** `GET /patients` chỉ trả bệnh nhân do chính mình
tạo hoặc đang có ca khám (`database_guide.md` mục 7: quyền của clinician trên
`patients` là `C R U (mình)`). `seed_demo` gán 4 bệnh nhân cho `bs.an`, nên đăng nhập
bằng `bs.binh` thì danh sách chọn **rỗng** — đúng luật, không phải lỗi.

**Trước khi demo bước 3, bảo đảm semantic index ICD-10 đã sẵn sàng.** Backend không
tự build embedding trong startup hoặc request. Lệnh sau build một lần, resume khi
lỗi và no-op nếu fingerprint hiện tại đã hoàn tất:

```bash
docker compose --env-file .env --profile icd10-indexing run --rm icd10-indexer
curl --fail http://localhost:8000/api/v1/status
```

Nếu chưa chạy lệnh này, SOAP vẫn được tạo nhưng ICD chỉ chạy lexical degraded:
candidate không được chọn sẵn, không đi downstream và luôn cần xác nhận thủ công.

Compose đọc `.env` để nội suy nhưng chỉ truyền các biến được khai báo cho từng
service. Không commit `.env`; người có quyền Docker vẫn có thể đọc environment qua
`docker inspect`/`docker compose config`, nên production nên dùng secret mount và
các biến `*_FILE`.

**Và kiểm dòng LLM lúc khởi động — làm việc này TRƯỚC khi demo.** Backend gọi thử
LLM một lần khi khởi động và in kết quả:

```bash
docker compose logs backend | grep "^backend-1  | LLM:"
# LLM: provider=GeminiProvider config=/app/config/llm.local.yaml — GỌI ĐƯỢC
```

Thấy **KHÔNG GỌI ĐƯỢC** thì `Sinh bản nháp` và trợ lý ghi chú sẽ trả 503; dòng
ngay dưới nói lý do. Nguyên nhân đã gặp thật: container backend **cũ hơn**
`docker-compose.override.yml`, nên `LLM_CONFIG_PATH` vẫn trỏ `config/llm.yaml`
(provider `openai`) trong khi khoá OpenAI trong `.env` chỉ là placeholder. Sửa:

```bash
docker compose up -d --force-recreate --no-deps backend
```

`docker compose up -d` bình thường **không** đủ — nó thấy image không đổi và giữ
nguyên container cũ cùng biến môi trường cũ.

### Tải tệp transcript (BL-012)

Bác sĩ tải bản ghi có sẵn thay vì gõ lại: **`.txt`, `.md`, `.docx`**, tối đa **5 MB**.
Vào tab *Bản ghi* của bàn làm việc → **Chọn tệp bản ghi** → **Tải lên và trích nội
dung**. Nội dung trích ra hiện ngay để bác sĩ rà soát; **trợ lý không tự chạy**.

```bash
curl --fail -X POST \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -F "file=@buoi-kham.docx" \
  http://localhost:8000/api/v1/encounters/$ENCOUNTER_ID/transcripts/upload
```

**Tệp gốc được giữ lại để đối chiếu** và là PHI, nên nằm ngoài repo và ngoài mọi
đường phục vụ tĩnh:

| | |
|---|---|
| Trong Docker | named volume `transcript_uploads` → `/var/lib/cna/transcript-uploads`. Sống qua `up --build` và `down`; chỉ `down -v` mới xoá |
| Chạy uvicorn trực tiếp | đặt `TRANSCRIPT_UPLOAD_DIR` sang một thư mục **ngoài** repo (mặc định `/var/lib/cna/...` thường không ghi được) — không ghi được thì API trả 503 kèm lý do |
| Xem tệp đã lưu | `docker compose exec backend ls -R /var/lib/cna/transcript-uploads` |

Tên tệp trên đĩa do máy chủ sinh (`<encounter_id>/<uuid>.<ext>`); tên gốc chỉ được
lưu làm metadata trong bảng `transcript_uploads`. Chi tiết và giới hạn: xem
`docs/evidence/BL-012.md`.

Trong Docker network, backend kết nối database qua hostname `postgres`. Xem
`.env.example` để cấu hình các biến `POSTGRES_*` và `DATABASE_URL` an toàn cho
container. Giá trị mặc định chỉ phù hợp phát triển cục bộ; thay `POSTGRES_PASSWORD`
trước khi triển khai ngoài môi trường local.

### Đăng nhập bác sĩ (BL-004)

```bash
docker compose exec backend python -m alembic upgrade head
docker compose exec backend python -m scripts.seed_users   # 2 bác sĩ + 1 admin
# Mở http://localhost:3000 và đăng nhập bằng tài khoản script in ra
```

| Endpoint | Cần gì |
|---|---|
| `POST /api/v1/auth/login` | email + mật khẩu → access token (15 phút) + refresh token (7 ngày) |
| `POST /api/v1/auth/refresh` | refresh token → cặp token mới, token cũ bị thu hồi ngay |
| `POST /api/v1/auth/logout` | refresh token → thu hồi đúng phiên đó |
| `GET /api/v1/auth/me` | access token |
| `POST /api/v1/auth/users` | access token của **admin** |
| `GET /api/v1/audit-logs` | access token của **admin**; chỉ đọc, lọc `actor_user_id`, `note_id`, `action` |
| `GET /api/v1/encounters[/{id}]` | access token; bác sĩ chỉ thấy ca khám của chính mình (chéo → 403) |

Mọi route dưới `/api/v1` mặc định **đóng**; danh sách công khai nằm ở
`PUBLIC_API_PATHS` trong `src/api/middleware.py`. Sai mật khẩu 5 lần liên tiếp
thì tài khoản bị khoá tạm 5 phút (HTTP 423 kèm `Retry-After`).

> **Trước khi deploy:** đặt `JWT_SECRET_KEY` riêng cho từng môi trường
> (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). Backend từ
> chối khởi động nếu `APP_ENV=production` mà vẫn dùng giá trị mặc định.
> Chi tiết thiết kế và bằng chứng: [docs/evidence/BL-004.md](docs/evidence/BL-004.md).

Frontend lấy địa chỉ API từ [`frontend/config.js`](frontend/config.js) (không
build, không biến môi trường). Muốn trỏ tạm sang môi trường khác mà không sửa
file: mở DevTools console và chạy `localStorage.setItem('apiBase', 'https://…/api/v1')`.

### Bước 4: Chạy kiểm tra trước khi mở PR

```bash
make check
```

Một phần test (đăng nhập, khoá tài khoản, phiên refresh) chạy trên PostgreSQL
thật và sẽ **tự skip** nếu máy chưa có DB. Muốn chạy đủ:

```bash
docker compose up -d postgres
export DATABASE_URL='postgresql+psycopg://clinical:clinical@localhost:5432/clinical_notes'
alembic upgrade head
pytest tests/ -q
```

CI luôn có sẵn Postgres và **coi mọi test bị skip là fail**, nên đừng dựa vào
việc skip để bỏ qua test hỏng.

Trước khi merge, GitHub yêu cầu CI `lint-and-test` và `frontend` phải xanh. Thiết lập branch protection cho `main` theo [hướng dẫn BL-001](docs/evidence/BL-001.md).

### Tải dữ liệu ACI benchmark VN

Dữ liệu benchmark nằm trong repository riêng và được đặt dưới thư mục `benchmarks/`.
Từ thư mục gốc của dự án, clone dataset vào đúng đường dẫn mặc định:

```bash
git clone https://github.com/nhuyhoan004/SOAP-Benchmark-VN.git benchmarks/SOAP-Benchmark-VN
```

Nếu đã clone trước đó, cập nhật dataset bằng:

```bash
git -C benchmarks/SOAP-Benchmark-VN pull --ff-only
```

Gold reference mặc định gồm 112 ca trong
`benchmarks/SOAP-Benchmark-VN/aci-benchmark-vi`. Lệnh không tham số chạy toàn bộ
112 ca.

### Chạy ACI SOAP benchmark

Runner tắt hoàn toàn nhánh ICD, sinh prediction/usage/timing và tự chấm quality,
cost, latency trong cùng thư mục run:

```bash
# Full 112 ca
python -m benchmarks.aci_soap_benchmark

# Canary 5 ca phân tầng ổn định
python -m benchmarks.aci_soap_benchmark --sample-size 5 --sample-seed 184

# A/B fast path: A3 dùng SOAP deterministic, A5 dùng grounded hybrid renderer
python -m benchmarks.aci_soap_benchmark --sample-size 12 --variant A5
```


Trước lần benchmark đầu tiên (hoặc sau khi cập nhật transcript/fact gold), dựng lại
release gold đã đối chiếu transcript. Lệnh này chỉ giữ clinical facts có assertion
rõ ràng; các fact SOAP-only hoặc còn mơ hồ được ghi vào `review_queue.jsonl`:

```bash
python -m benchmarks.metrics.review_fact_gold
```

Mặc định runner chạy toàn bộ metric offline trong `benchmarks/metrics/`: structured
Concept Fact/Strict Semantic Fact đối chiếu `clinical_events` với fact gold đã duyệt
theo transcript, prediction coverage, SOAP section structure, cost và latency. Các
metric text-overlap/proxy không được sử dụng vì độ giống reference note không chứng
minh tính đúng đắn lâm sàng. Chỉ dùng `--skip-evaluation` khi muốn bỏ qua toàn bộ bước chấm điểm.

Với run chuẩn, không truyền `--output`: runner tự giữ chỗ nguyên tử cho thư mục kế tiếp theo mẫu
`benchmarks/outputs/benchmark_soap_<n>` (`_1`, `_2`, `_3`, ...) và không ghi đè run cũ.
Chỉ dùng `--output` khi chủ động cần một đường dẫn tùy chỉnh ngoài chuỗi run đánh số.

Mỗi run lưu `selected_references.jsonl`, `predictions.jsonl`, `metrics.json`, `fact_metrics.json`,
`performance.json`, `gate_report.json`, `run_summary.json` và snapshot/hash của prompt. Với partial
run, evaluator luôn dùng chính `selected_references.jsonl`; không đối chiếu N
prediction với cả 66 reference vì coverage của hai tập không tương ứng.
`--limit N` chỉ dành cho debug tuần tự; dùng `--sample-size N` cho so sánh A/B.

Runner có thể chỉ sinh artifact bằng `--skip-evaluation`. Khi chấm lại thủ công,
luôn trỏ `--references` vào manifest của chính run:

```bash
python -m benchmarks.metrics.evaluate_all \
  --references path/to/run/selected_references.jsonl \
  --predictions path/to/run/predictions.jsonl \
  --output path/to/run/metrics.json \
  --require-full-coverage \
  --include-cases
```

Nếu không có `--require-full-coverage`, evaluator vẫn ghi report và trả exit code `0` để hỗ trợ audit canary/partial.
Khi bật cờ này, command trả `1` nếu bất kỳ reference nào thiếu prediction, chỉ có SOAP rỗng, workflow lỗi,
`safe_partial`, critical coverage issue, hoặc output kind không phải final; lỗi input/schema vẫn trả `2`.

Evaluator chỉ đọc reference/prediction và không gọi LLM, PostgreSQL hay nhánh ICD.
`metrics.json` chỉ đánh giá prediction coverage và SOAP section structure. `fact_metrics.json`
chấm structured clinical events bằng ghép một-một exact canonical `event_type + concept`;
Strict Semantic Fact còn yêu cầu đúng
polarity, temporality, documentation context, verification và qualifiers. SOAP-derived fact gold cũ chỉ dùng
diagnostic. Release gate dùng `fact-gold-vi-transcript`: chỉ clinical facts có `support.kind=transcript_supported`,
normalized recall ≥55%, polarity ≥90% và qualifier ≥89%. Cost/latency không tham gia composite score. Tuy nhiên,
`performance.overall.latency_gate` và `gate_report.json` áp dụng hard gate riêng cho full-final SOAP: exception,
SOAP rỗng, `safe_partial` hay critical coverage issue đều làm gate fail dù timing quan sát dưới 30 giây. Notebook
`benchmarks/notebooks/aci_benchmark_analysis.ipynb` có thể phân tích các artifact
`benchmark_soap_<n>` đã tồn tại trong `benchmarks/outputs/`.

## Cấu trúc dự án

```
├── src/
│   ├── workflow/         # 🧠 LangGraph workflow chuẩn (transcript → SOAP → ICD → review)
│   ├── transcript/       #    Chuẩn hoá transcript, nhận diện người nói
│   ├── stt/              #    Speech-to-text (batch + realtime)
│   ├── extraction/       #    Trích xuất ClinicalEvent evidence-first
│   ├── completeness/     #    Kiểm tra thiếu thông tin
│   ├── soap/             #    Dựng và diễn đạt SOAP có kiểm soát
│   ├── icd/              #    ICD-10 retrieval + eligibility
│   ├── guardrails/       #    Semantic guard, an toàn đầu ra
│   ├── llm/              #    Client LLM, cấu hình provider
│   ├── api/              # 🌐 FastAPI routes, auth, middleware
│   ├── db/ models/ schemas/ services/
│   ├── evaluation/       #    LLM-judge, đánh giá chất lượng SOAP
│   ├── config.py         # ⚙️ Pydantic Settings
│   └── main.py           # 🚀 App entry point
├── frontend/             # Next.js app cho bác sĩ
├── alembic/              # Migration CSDL
├── config/               # Cấu hình LLM, ICD retrieval, từ vựng y khoa
├── benchmarks/           # 📊 Benchmark SOAP (ACI) và ICD, tách khỏi backend production
├── eval/                 # Kết quả evaluation
├── tests/                # 🧪 pytest suite
├── scripts/              # Seed dữ liệu, demo tunnel, render sơ đồ
├── deploy/               # Terraform (AWS), Caddy, stack DevOps
├── docs/
│   ├── ai-integration/   #    Kiến trúc AI core, hướng dẫn tự kiểm thử, báo cáo ICD RAG
│   ├── architecture/     #    Sơ đồ, CSDL, hạ tầng
│   ├── deployment/       #    So sánh nền tảng deploy
│   ├── design/           #    UI flow & wireframe
│   └── evidence/         #    Bằng chứng nghiệm thu từng backlog item
├── Dockerfile            # 🐳 Multi-stage build
├── docker-compose.yml    # 🐙 Dev stack
├── docker-compose.prod.yml
└── .github/workflows/    # ⚡ CI/CD (GitHub Actions)
```

## 🛠 Tech Stack

| Layer | Technology |
|-------|-----------|
| AI workflow | LangGraph + LangChain |
| LLM | OpenAI (mặc định `gpt-4o-mini`, cấu hình trong `config/llm.yaml`) |
| Backend | FastAPI, Python 3.11 |
| Frontend | Next.js 16 + React 19 + TypeScript |
| Database | PostgreSQL 16 + pgvector, SQLAlchemy + Alembic |
| DevOps | Docker Compose, GitHub Actions, Terraform (AWS EC2), Caddy, Prometheus + Grafana |
| Testing | pytest + pytest-asyncio, Ruff |

## 📄 License

MIT
