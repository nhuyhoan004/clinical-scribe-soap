# Setup BGE-M3 embedding qua OpenRouter

## 1. Tạo API key

Tạo key trong OpenRouter dashboard, nạp credit và không commit key vào Git.
Model dùng cho ICD retrieval là `baai/bge-m3`; endpoint là:

```text
POST https://openrouter.ai/api/v1/embeddings
```

Tài liệu chính thức:

- <https://openrouter.ai/docs/api/reference/embeddings>
- <https://openrouter.ai/baai/bge-m3>

## 2. Khai báo secret

Local PowerShell:

```powershell
Copy-Item .env.example .env
```

Sau đó điền trong `.env`:

```dotenv
OPENROUTER_API_KEY=sk-or-v1-...
ICD_RETRIEVAL_CONFIG_PATH=config/icd_retrieval.yaml
SOAP_RETRIEVAL_MODEL=baai/bge-m3
SOAP_RETRIEVAL_TIMEOUT_SECONDS=8
SOAP_RETRIEVAL_RETRIES=0
```

Docker Compose đã forward `OPENROUTER_API_KEY` vào backend. Trên Render, đặt
secret cùng tên trong Dashboard; `render.yaml` chỉ khai báo tên, không chứa giá trị.

SOAP template/few-shot retrieval dùng chung key này và gọi endpoint embeddings
của OpenRouter. Nếu thiếu key hoặc API lỗi, SOAP tự chuyển sang lexical retrieval;
không làm thất bại workflow tạo ghi chú.

## 3. Cấu hình retrieval

File `config/icd_retrieval.yaml` mặc định:

```yaml
dense:
  backend: openrouter
  model_identifier: baai/bge-m3
  api_base_url: https://openrouter.ai/api/v1
  api_timeout_seconds: 30
  api_max_retries: 2
  api_referer: ""
  api_title: Clinical Scribe ICD RAG
  api_data_collection: deny
  api_allow_fallbacks: false
  api_provider_order: []
  max_length: 256
  index_batch_size: 32
  query_batch_size: 1
  multi_view: true
```

`api_provider_order` nên được pin sau khi benchmark và compliance duyệt provider.
Thay catalog, model, dimension, normalization hoặc view-builder sẽ tạo fingerprint mới.

## 4. Smoke test API

```powershell
$headers = @{ Authorization = "Bearer $env:OPENROUTER_API_KEY" }
$payload = @{
  model = "baai/bge-m3"
  input = @("tăng huyết áp", "cao huyết áp")
  encoding_format = "float"
  provider = @{
    data_collection = "deny"
    allow_fallbacks = $false
  }
} | ConvertTo-Json -Depth 5

$response = Invoke-RestMethod -Method Post `
  -Uri "https://openrouter.ai/api/v1/embeddings" `
  -Headers $headers `
  -ContentType "application/json" `
  -Body $payload

$response.model
$response.data.Count
$response.data[0].embedding.Count
```

Kết quả mong đợi: model BGE-M3, hai embedding và mỗi embedding có 1024
chiều.

## 5. Build semantic index ICD-10

Khởi động ứng dụng trước; backend tự chạy migration nhưng không embed catalog:

```bash
docker compose up -d --build
docker compose --env-file .env --profile icd10-indexing run --rm icd10-indexer
```

Indexer lưu dữ liệu bền vững trong PostgreSQL:

```text
icd10_embedding_sets
icd10_embedding_views.embedding vector(1024)
```

Chạy lại cùng fingerprint trả `no_op=true`, `api_request_count=0`. Build lỗi giữ
tiến độ theo `set_id` và lần sau chỉ embed các view còn thiếu. Backend vẫn tạo SOAP;
ICD chuyển sang degraded review-only cho đến khi có active set `ready`.

## 6. Chạy benchmark

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.icd.benchmark `
  --stage stage_5_hybrid_rerank `
  --profile pgvector `
  --output outputs\icd_pgvector.json
```

Profile mặc định `pgvector` đọc active embedding set đã build trong PostgreSQL;
không build lại catalog NPZ. Khi chạy từ máy host với PostgreSQL được publish ở
cổng 5432, đặt `DATABASE_URL` dùng host `localhost`. Fingerprint của active set
phải khớp catalog và retrieval config hiện tại.

Chạy bốn ablation profile dùng cache NPZ riêng:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.icd.benchmark `
  --stage stage_5_hybrid_rerank `
  --profile all `
  --output outputs\icd_embedding_ablation.json
```

Không chấp nhận kết quả dense nếu report có
`environment_blocked=true` hoặc workflow degrade sang
`lexical_rerank_safety_fallback`.

## 7. Lỗi thường gặp

| Lỗi | Kiểm tra |
|---|---|
| `OPENROUTER_API_KEY is not configured` | Secret có được inject vào process không |
| HTTP 401 | Key sai, hết hiệu lực hoặc sai project |
| HTTP 402 | Tài khoản không đủ credit |
| HTTP 404 | Sai model slug; phải là `baai/bge-m3` |
| HTTP 429 | Rate limit; giảm batch/concurrency hoặc liên hệ provider |
| Timeout/5xx/529 | Kiểm tra provider health, routing và outbound network |
| Index bị build lại | Kiểm tra model, dimension, catalog, normalization và view-builder fingerprint |

## 8. Bảo mật dữ liệu

Catalog prebuild không chứa thông tin bệnh nhân. Online query có thể chứa
grounded clinical context, vì vậy phải:

- giữ `api_data_collection: deny`;
- không gửi toàn transcript;
- không log API key hoặc raw request body;
- phê duyệt provider, DPA/BAA, data residency và retention policy trước production.

Thiết lập kỹ thuật không thay thế yêu cầu compliance của đơn vị y tế.
