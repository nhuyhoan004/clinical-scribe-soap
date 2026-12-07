# Chuẩn bị demo MVP — bản nháp sống sót qua F5, thứ tự ICD, tốc độ

Không phải một story trong backlog. Đây là ba lỗi tìm ra khi đi thử trọn đường demo
MVP (tải bản ghi → sinh SOAP → duyệt → ký) trên dữ liệu của `scripts/seed_demo.py`,
cùng cách sửa và số đo.

## 1. Sinh SOAP xong, tải lại trang là mất

**Triệu chứng.** Bấm "Sinh bản nháp", SOAP hiện ra. F5 → bốn khối trắng, checklist
và mã ICD cũng mất. Bấm "Sinh bản nháp" lại thì chạy agent lần nữa (~15-90 giây).

**Nguyên nhân.** Note đã nằm trong CSDL ngay khi agent chạy xong — `POST
/encounters/{id}/notes` lưu thật. Cái mất là `note_id` phía client: nó chỉ nằm trong
state React. Và **không có route nào cho biết note của một ca khám là note nào**, nên
mất `note_id` là mất luôn đường về, dù dữ liệu vẫn còn nguyên.

**Sửa.** Thêm `GET /encounters/{encounter_id}/notes` (mới nhất trước). Giao diện gọi
nó khi mở ca khám và đổ lại SOAP + checklist + mã ICD.

Phải là GET. `POST /encounters/{id}/notes` với `force=false` cũng trả về bản nháp cũ,
nhưng với ca khám **chưa** có note thì nó chạy agent — mở lại một tab không được phép
tốn một lượt gọi LLM.

| | |
| --- | --- |
| Route | `src/api/notes.py::list_notes_for_encounter` |
| Truy vấn | `src/services/note_review.py::list_encounter_notes` |
| Giao diện | `AppStateProvider::loadSavedNote` + effect theo `workspace.id` |
| Test | `tests/test_api/test_encounter_notes_list.py` (8 test) |

Hai chi tiết đáng giữ:

- **Thứ tự phải xác định.** Hai note tạo trong cùng transaction có `created_at`
  giống nhau (Postgres lấy `now()` theo transaction), nên `ORDER BY created_at DESC`
  một mình cho thứ tự tuỳ ý — mà giao diện lấy phần tử đầu. Thêm `id DESC` làm tiêu
  chí phụ. Test `test_notes_are_returned_newest_first` tự đẩy `created_at` ra xa để
  kiểm đúng thứ tự chứ không kiểm nhầm cách phá thế bằng nhau.
- **Không đè lên phần đang sửa.** `hydrateNote` chỉ điền ô soạn thảo khi ca khám
  chưa có chữ trong đó. Bác sĩ sửa SOAP, bấm qua ca khác rồi bấm về thì phần sửa
  vẫn còn.

**Kiểm chứng trên trình duyệt.** Mở thẳng `/encounters/<id>` (đúng như F5):

```
TAB SOẠN GHI CHÚ      S: 216 ký tự  O: 160  A: 71  P: 164
chip                  Bản nháp — đã lưu trên máy chủ
checklist             Dữ kiện cần kiểm (1/1 chưa xong)
TAB MÃ ICD            5 mã, đủ trạng thái "Chờ bác sĩ xử lý"
```

### Phần sửa tay thì vẫn chỉ ở trong bộ nhớ — nói rõ ra

Note đã sinh thì sống qua F5; chữ bác sĩ vừa sửa mà chưa bấm lưu thì không. Không
tự lưu vào `localStorage` (đó là PHI) và không tự PATCH sau mỗi lần gõ (mỗi lần là
một dòng audit `EDIT_NOTE`). Thay vào đó:

- chip **"Có sửa chưa lưu"**, nút Lưu chuyển thành nút chính;
- `beforeunload` hỏi lại trước khi rời trang;
- **`signNote` lưu trước khi ký.** Đây là lỗi đúng nghĩa, không phải tiện nghi: hộp
  thoại ký cho bác sĩ soát chữ trong ô soạn thảo, còn máy chủ ký nội dung trong
  CSDL. Không lưu trước thì bác sĩ soát một bản, ký một bản khác — và ký xong là
  note bị khoá.

## 2. Mã ICD hiện ung thư phổi lên trên viêm phổi

**Triệu chứng.** Ca "viêm phổi mắc phải cộng đồng thuỳ dưới phổi phải" ra 5 mã, thứ
tự: J67.8 (viêm phổi quá mẫn do bụi hữu cơ), **C34.3 (u ác tính thùy dưới phổi)**,
J18.1 (viêm phổi thùy), J69.8, J69.1.

**Nguyên nhân — không phải ở bước xếp lại.** Bước LLM xếp lại đã làm đúng: trong
CSDL, `rationale` của J18.1 ghi "Truy xuất **hạng 1**". Gọi thẳng reranker cũng đúng:

```
TRƯỚC khi xếp lại: A15.0, J18, J12, J85.1, J67.3
LLM trả về:        J18.1, J18.9
SAU khi xếp lại:   J18.1, J18.9, J18, A15.0, J12
```

Thứ tự bị mất ở **đường lưu và đường đọc**. `note_icd_suggestions` không có cột
hạng — hạng chỉ nằm trong câu chữ `rationale`, chỗ không truy vấn được — nên
`list_icd_suggestions` sắp theo `confidence`. Mà `confidence` là điểm RRF của bộ tra,
và sau khi LLM xếp lại thì nó không còn khớp thứ tự lâm sàng:

| hạng | mã | | `confidence` |
| --- | --- | --- | --- |
| 1 | J18.1 | viêm phổi thùy | 0.02942 |
| 2 | J67.8 | viêm phổi quá mẫn do bụi | 0.03126 |
| 3 | C34.3 | **u ác tính thùy dưới phổi** | 0.02944 |

Sắp theo điểm là **hoàn tác sạch** việc bước xếp lại vừa làm.

**Sửa.** Cột `rank` (revision `20260813_09`, `CHECK rank >= 1`), ghi từ
`suggestion.rank` khi lưu, `list_icd_suggestions` sắp theo nó. Dòng cũ chưa có hạng
xuống cuối (`NULLS LAST`) và vẫn xếp theo điểm, nên dữ liệu đã lưu không đảo lộn.

| | |
| --- | --- |
| Migration | `alembic/versions/20260813_09_note_icd_suggestion_rank.py` |
| Lưu | `src/services/note_generation.py::_persist_icd_suggestions` |
| Đọc | `src/services/note_review.py::list_icd_suggestions` |
| Test | `tests/test_api/test_note_icd_order.py` (4 test, dựng lại đúng số liệu trên) |

Bài học đã ghi vào docstring của `src/icd/rerank.py`: thứ tự bước đó sinh ra chỉ có
giá trị nếu đường lưu và đường đọc giữ được nó.

## 3. Sinh note mất 89 giây

**Đo.** `POST /encounters/{id}/notes` trên ca khám demo: **89 giây**. Hồ sơ hoá bước
ICD tìm ra hai khoản trả lại **mỗi lần tra**:

| Khoản | Trước | Sau |
| --- | --- | --- |
| `ICDCatalogIndex.records()` dựng lại 15.843 object pydantic | 0,20s | 0,0000s |
| `numpy.load()` đọc `icd10_dense.npz` 46 MB rồi ép sang float64 (~97 MB) | ~7,6s | 0s |

Cả hai giờ được cache trong instance, khoá theo `(source_sha256, model_identifier,
embedding_schema_version)` để cache tự vô hiệu khi đổi danh mục hay đổi model.

**Còn lại là tiền nạp một lần cho cả tiến trình** (model sentence-transformers +
embedding). Đo trong container:

```
truy vấn 1: 77.31s      truy vấn 2: 0.10s      truy vấn 3: 0.15s      truy vấn 4: 0.14s
```

Không làm gì thì 77 giây đó rơi vào lần bác sĩ bấm "Sinh bản nháp" **đầu tiên** sau
mỗi lần khởi động lại backend. `src/icd/warmup.py` trả trước khoản đó ở luồng nền
trong lifespan:

```
backend-1  | Đã hâm nóng đường tra ICD trong 47.5s
```

Bọc kín lỗi (hâm nóng thất bại chỉ có nghĩa là lời tra đầu lại chậm, không được làm
API không khởi động được), và bỏ qua khi `APP_ENV=test`. Dùng `print` chứ không
`logging`: dự án chưa cấu hình logging ở đâu, nên `logger.info` dưới uvicorn không
có handler nào nhận — đã thử và mất thật.

**Sau khi hâm nóng: sinh note còn 15 giây** (cùng ca khám, `force=true`, `status:
created`, 5 mã ICD, 1 mục checklist).

## Dữ liệu demo

`scripts/prune_test_encounters.py` dọn ca khám thử nghiệm (`BN-DEMO-*`) tích lại
trong DB dev, kèm transcript / tệp tải lên / bản ghi âm của chúng. Mặc định là chạy
thử; `--yes` mới xoá.

Ca khám **đã có note thì không xoá** — `audit_logs.note_id` là FK `ON DELETE
RESTRICT`, dấu vết kiểm toán được thiết kế để không xoá được. Script bỏ qua và báo
lại chứ không tắt constraint. Trên DB dev: 20 ca xoá được, 2 ca bị giữ vì đã có note.

## 4. Bản demo qua Cloudflare Tunnel: sinh SOAP trả 422

**Triệu chứng.** Trên link tunnel, `Sinh bản nháp` báo *"Trợ lý chưa dựng được note:
Không trích xuất được sự kiện lâm sàng nào từ transcript"* — với một bản ghi hoàn
toàn bình thường (có chẩn đoán trong lượt bác sĩ, có kế hoạch).

**Nguyên nhân: container backend CŨ HƠN `docker-compose.override.yml`.**

`docker compose up -d` thấy image không đổi nên **giữ nguyên container cũ cùng biến
môi trường cũ**. Container đang chạy khi đó do `scripts/demo_tunnel.sh` tạo từ trước,
nên nó mang:

| | container cũ | compose resolve ra |
| --- | --- | --- |
| `CORS_ORIGINS` | URL tunnel *(script export)* | `http://localhost:3000` |
| `LLM_CONFIG_PATH` | `config/llm.yaml` → provider **openai** | `/app/config/llm.local.yaml` → **gemini** |

`.env` chỉ có `OPENAI_API_KEY=sk-your-key-here` (placeholder), nên mọi lượt gọi LLM
trả 401. Lỗi thật, lấy được bằng cách gọi thẳng gateway trong container:

```
LLMProviderError: LLM request failed: Error code: 401 —
  'Incorrect API key provided: sk-your-****here'
```

Hai vấn đề là **hai mặt của cùng một container cũ**: nó có CORS đúng (nên trang chạy
được) nhưng LLM sai (nên sinh SOAP chết).

**Và không thể có cả hai**, vì override ghi cứng `CORS_ORIGINS: "http://localhost:3000"`
— giá trị HẰNG trong file override thắng phần nội suy `${CORS_ORIGINS:-...}` của
`docker-compose.yml`, vô hiệu hoá cả biến shell lẫn `.env`. Nên `demo_tunnel.sh`
export URL tunnel rồi tạo lại backend mà container vẫn nhận `localhost:3000`.

**Sửa.**

1. Bỏ `CORS_ORIGINS` khỏi `docker-compose.override.yml` (file local, gitignore) —
   file gốc đã nội suy đúng, và tunnel tự lo phần CORS của nó.
2. `docker compose up -d --force-recreate --no-deps backend` — `up -d` thường
   **không** đủ.

Kết quả, kiểm qua đúng hai URL tunnel:

```
access-control-allow-origin: https://trailers-reactions-makes-ryan.trycloudflare.com
preflight OPTIONS: 200
đăng nhập qua tunnel: OK
sinh SOAP: status created, 5 mã ICD, 1 mục checklist
```

### Thông báo lỗi đã chỉ sai chỗ — sửa ở gốc

Đây là phần đắt nhất của sự việc: lỗi **khoá LLM** hiện ra thành *"Không trích xuất
được sự kiện lâm sàng nào từ transcript"*, tức là bảo bác sĩ đi sửa bản ghi vốn không
sai gì.

Vì sao: node trích xuất **bắt** `LLMProviderError` rồi trả `status="failed"`, nên
`graph.ainvoke` không raise và nhánh `AgentUnavailableError` (503) không bao giờ chạy
— pipeline rơi vào `WORKFLOW_FAILURES["extraction_failed"]` (422).

`resolve_and_ground_clinical_facts` đã gắn sẵn `issue_type="llm_error"` cho đúng
trường hợp này. `note_generation._llm_unavailable()` đọc nó và raise
`AgentUnavailableError`, nên giờ:

| Nguyên nhân thật | Trả về |
| --- | --- |
| Provider lỗi / khoá sai / hết quota | **503** "Trợ lý AI hiện không gọi được (lỗi phía máy chủ, không phải do bản ghi)" |
| Bản ghi thật sự thiếu dữ kiện | **422** như trước |

Test: `test_llm_failure_is_503_not_a_complaint_about_the_transcript` (2 tham số) và
`test_extraction_failure_without_llm_error_still_blames_the_transcript` — cái thứ hai
để không ai gộp hai nguyên nhân lại thành một.

### Và để lần sau lộ ra ngay lúc khởi động

`src/llm/preflight.py` gọi thử LLM một lần trong lifespan và in kết quả:

```
LLM: provider=GeminiProvider config=/app/config/llm.local.yaml — GỌI ĐƯỢC
```

Không chặn khởi động (đăng nhập, danh sách ca khám, xem bản ghi vẫn phải chạy khi
trợ lý chết) và bỏ qua khi `APP_ENV=test`. Cắt thông điệp lỗi ở 200 ký tự để không
rải mẩu khoá API vào log.

**Runbook trước mỗi buổi demo** (đã thêm vào README):

```bash
docker compose logs backend | grep "| LLM:"        # phải thấy GỌI ĐƯỢC
docker compose logs backend | grep "hâm nóng"      # ICD đã nạp xong chưa
```

## Điều còn lại

- **`force=true` tạo note MỚI mỗi lần**, không thay bản nháp cũ. Bấm "Sinh lại" ba
  lần là ba dòng `notes` cùng ca khám. Giao diện lấy bản mới nhất nên hiện đúng, và
  mỗi note có snapshot v1 riêng — nhưng nếu đó không phải ý định của BL-016 thì đây
  là chỗ sửa.
- **Chưa lưu được hội thoại trợ lý.** F5 là mất khung chat; không có bảng và không
  có route cho nó.
- `ruff format --check src/ tests/` đang đỏ ở **35 file** không liên quan tới đợt
  này (`src/icd/dense.py` ở HEAD cũng đỏ) — do bump ruff, cần một lần format riêng.
