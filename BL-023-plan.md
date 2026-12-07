# BL-023 — Từ điển ICD-10 cho bác sĩ

## Context

Hiện tại bác sĩ chỉ nhìn thấy mã ICD ở một chỗ duy nhất: danh sách do AI gợi ý trong
`IcdPanel`, chấp nhận hoặc bỏ. Không có cách nào để **tra cứu** danh mục ICD-10, và
không có cách nào để **tự thêm** một mã mà AI không tìm ra. Khi bộ truy xuất bỏ sót
(hoặc chạy ở chế độ `lexical_only`), bác sĩ bị kẹt — không có đường vòng.

Việc cần làm: một từ điển ICD-10 tra cứu được, đặt ở sidebar như một mục riêng, dùng
lại được làm bộ chọn mã khi bác sĩ muốn thêm tay vào note.

Dữ liệu đã sẵn sàng: `data/icd10/processed/icd10_vi.jsonl` (15.843 mã, 22 chương,
211 khối) đã chứa nguyên vẹn 100% nội dung file Excel gốc — đã đối chiếu 459.447 ô,
sai khác bằng 0 sau khi chuẩn hóa khoảng trắng và Unicode NFC.

**Quyết định đã chốt với người dùng:**

| Câu hỏi | Chốt |
|---|---|
| Phạm vi | Tra cứu **+** thêm tay vào note (làm trọn) |
| Độ sâu cây | 4 tầng: Chương → Khối → Nhóm 3 ký tự → Mã. Tiểu khối hiện ở khung chi tiết |
| Mã tử vong | Dự án chỉ khám bệnh nhân sống → `mortality_only` (12 mã) chặn ở phần thêm tay, vẫn tra cứu được |
| Nguồn dữ liệu | Mở rộng index chung, kèm cổng kiểm chứng byte-by-byte |

---

## ⛔ Ràng buộc cứng — đọc trước khi gõ dòng code đầu tiên

Đêm 20/08 vừa mất nhiều giờ để build 64.391 embedding ICD qua OpenRouter (9 lần
dính rate-limit). Ba thứ dưới đây làm hỏng thành quả đó:

1. **Không sửa** `data/icd10/processed/icd10_vi.jsonl`, file alias, hay modifier
   config. `embedding_fingerprint()` (`src/icd/postgres_dense.py:134`) băm sha256 của
   chúng → đổi 1 byte = build lại toàn bộ 64k view.

2. **Không sửa `src/icd/views.py`.** `derive_dense_views()` (dòng 23) sinh ra chính
   đoạn text đã đem đi embed. Dòng 46-53 dựng phần phân cấp và *trông rất hợp lý để
   thêm chương vào* — thêm là mọi view đổi nội dung. Tệ hơn: nếu không bump
   `VIEW_BUILDER_VERSION` thì embedding lệch với text của chính nó mà **không có gì
   báo lỗi**; còn bump thì build lại từ đầu.

3. Trong `derive_retrieval_fields()` (`src/icd/text.py:103`) **chỉ được thêm key mới
   vào dict trả về**. Không chạm `lexical_parts` / `dense_parts` — `lexical_text` nuôi
   bộ truy xuất lexical, `dense_text` nuôi embedding.

**Phạm vi chạm vào lớp AI:** đúng 3 file (`models.py`, `text.py`, `index.py`), toàn
bộ là thêm mới. Không đụng `views.py`, `dense.py`, `postgres_dense.py`, `lexical.py`,
`retrieval.py`, `query.py`, `src/workflow/`, `src/llm/`, hay bất kỳ prompt nào.

---

## Phase 0 — Cổng kiểm chứng (bắt buộc, làm trước)

Biến "cẩn thận" thành "chứng minh được". Script để ở scratchpad, không commit.

1. Trước khi sửa gì: với cả 15.843 bản ghi, dump `lexical_text`, `dense_text`, và
   output `derive_dense_views()` → lưu sha256 từng bản ghi + hash tổng làm baseline.
2. Sau khi xong Phase A1: chạy lại, **phải giống nhau từng byte**.
3. Lệch dù 1 bản ghi → dừng, sửa lại, chưa mất gì.
4. Kiểm tra kèm: bộ embedding vẫn `status=ready`, `active=true`,
   `completed_view_count=64391`, fingerprint không đổi.

Không qua cổng này thì không sang Phase B.

---

## Phase A — Backend: API danh mục ICD

### A1. Bổ sung trường phân cấp (thuần additive)

`chapter` có trong JSONL nhưng bị rơi ở khâu nạp index, nên runtime không truy vấn
được — đây là lý do chưa dựng được 2 tầng trên của cây.

- **`src/icd/models.py`** — `ICDRecord` (dòng 132) thêm `chapter_number: str = ""`,
  `chapter_name_vi: str = ""`, `block_code_range: str = ""`. Có default vì
  `_ICDModel` đặt `extra="forbid"`.
- **`src/icd/text.py`** — `derive_retrieval_fields()` đọc `raw["chapter"]` và
  `raw["block"]["code_range"]` y như cách nó đang đọc `block` / `three_character_group`
  ở dòng 108-111, rồi thêm 3 key vào dict trả về (~dòng 143). **Không chạm
  `lexical_parts` / `dense_parts`.**
- **`src/icd/index.py`** — thêm 3 cột vào DDL `icd_entries` (dòng 162); **không thêm
  vào `icd_fts`** (đổi bảng FTS là đổi kết quả truy xuất lexical). Thêm tên trường vào
  whitelist `fields` trong `_record_from_payload` (dòng 257), mở rộng `_record_values`
  và `_record_from_row`. Bump `INDEX_SCHEMA_VERSION` `"icd-fts-v4"` → `"icd-fts-v5"`
  để index tự dựng lại (vài giây, offline, không tốn API).

### A2. Method duyệt/tìm công khai trên `ICDCatalogIndex`

`LexicalRetriever` đang thò tay vào `index._connection` / `index._lock` (private).
Không nhân rộng kiểu đó — thêm method công khai, mỗi cái tự giữ `self._lock`:

- `chapters()` — gom nhóm theo `chapter_number`, kèm số mã
- `blocks_in_chapter(chapter_number)`
- `groups_in_block(block_code_range)`
- `codes_in_group(parent_code)`
- `browse_search(q, limit, offset) -> (rows, total)`

**Vì sao viết tìm kiếm riêng thay vì dùng lại `LexicalRetriever.retrieve`:**
`src/icd/lexical.py:45-56` — nếu query *trông giống* mã mà không khớp chính xác, nó
`return []` ngay, bỏ qua FTS. Với ô tìm kiếm của từ điển thì gõ dở dang sẽ ra rỗng.
Nó cũng không có offset (chỉ `top_k`), và trọng số bm25 được chỉnh cho câu truy vấn
lâm sàng chứ không phải tra từ điển. Nó trả `RetrievalHit` kèm điểm số lâm sàng —
thứ từ điển không nên hiển thị.

`browse_search` dùng lại chính bảng `icd_fts` sẵn có (tokenizer đã đặt
`remove_diacritics 2` → gõ `"benh ta"` vẫn ra `"Bệnh tả"`): tiền tố mã
(`code LIKE 'J2%'`) UNION FTS trên tên/alias, ưu tiên khớp mã trước rồi tới bm25,
kèm `LIMIT`/`OFFSET`.

Chi tiết một mã dùng lại `index.get()` (dòng 95, khớp `record_id` / `code` /
`code_normalized`, ném `KeyError`).

### A3. Dependency + router

- Provider `@lru_cache(maxsize=1)` + dependency `get_icd_catalog()`, theo đúng idiom
  `clinical_graph` / `get_clinical_graph` ở `src/services/note_generation.py:86-103`,
  để test override được qua `app.dependency_overrides`.
- **Không bao giờ gọi `index.close()` trong request handler** — nó pop khỏi
  `_OPEN_INDEXES` và đóng connection sqlite mà workflow đang dùng chung.
- Handler để **sync `def`** như mọi route đọc khác → FastAPI đẩy sang threadpool;
  `RLock` + `check_same_thread=False` làm việc này an toàn.
- **`src/api/icd_catalog.py`** mới: `APIRouter(prefix="/icd", tags=["icd"])`
  - `GET /icd/chapters`
  - `GET /icd/tree?chapter=&block=&group=` — nạp con theo tầng (lazy)
  - `GET /icd/search?q=&limit=&offset=`
  - `GET /icd/codes/{code}` — `KeyError` → 404
- Gác bằng `CurrentUser` (`src/api/deps.py:68`). Đây là dữ liệu tham chiếu, không phải
  PHI → **không** giới hạn `require_roles(CLINICIAN)`, admin đọc được.
- Schema đặt trong `src/models/schemas.py` dưới banner `# ---- ICD catalog (BL-023) ----`,
  đặt tên `IcdCatalog*` theo phong cách API hiện có.
- Đăng ký ở `src/main.py` trong khối `include_router` với `prefix="/api/v1"`.
- **Không** thêm vào `PUBLIC_API_PATHS` (`src/api/middleware.py:22-29`) — route phải
  đóng sau token.

---

## Phase B — Frontend: trang từ điển ở sidebar

### B1. Gắn vào điều hướng (đúng 4 chỗ)

- `frontend/lib/nav.ts:9` — thêm `"icd"` vào union `PageKey`; thêm nhánh
  `if (pathname.startsWith("/icd")) return "icd";` **trước** fallback `return "overview"`.
- `frontend/lib/constants.ts` — thêm vào **cả hai** map `PAGE_TITLES` (dòng 96) và
  `PAGE_PATHS` (dòng 107).
- `frontend/app/(shell)/layout.tsx:84-87` — thêm vào nhóm `clinical` (cạnh "Ca khám"),
  không phải nhóm "Hệ thống": đây là công cụ tra cứu lâm sàng. Icon `"icd"` đã có sẵn
  (`Icon.tsx:18`). Mục không nằm trong `groups` sẽ bị rơi về icon `dashboard` ở
  breadcrumb, nên phải thêm ở đây.

### B2. Helper API

Thêm vào `frontend/lib/api.ts` các hàm một dòng trả `Promise<Response>`, theo mẫu
`auditLogs` (dòng 324-328) cho phần query string.

### B3. Trang `frontend/app/(shell)/icd/page.tsx`

- `"use client"`, `<PageHead>` + `<Card flush>`; thứ tự triage cố định như
  `queue/page.tsx:40-97`: `loading → error → empty → nội dung`.
- Bố cục 2 cột: trái là cây (nạp lazy theo tầng), phải là chi tiết mã.
- State để **local** (`useState`/`useEffect`), **không** đưa vào `AppStateProvider` —
  provider dành cho state nhiều màn hình cùng đọc (xem chính doc comment của nó,
  dòng 4-8). Tiền lệ: `CreateEncounterDialog` tự nạp `/patients` cục bộ.
- Ô tìm kiếm dùng lại `Toolbar` (`components/ui/table.tsx:187`), debounce ~250ms.
- Phân trang dùng `Pager` (`components/ui/table.tsx:98`) nhưng **phân trang phía
  server** — `Pager` gốc chỉ cắt mảng ở client, 15.8k mã không render phẳng được và
  codebase không có helper virtualization nào.
- **Component cây phải viết mới** — codebase không có tree/accordion nào (chỗ duy
  nhất có disclosure là `<details>` thô ở `TranscriptPanel.tsx:78`). Thêm
  `frontend/components/screens/icd/IcdTree.tsx` và `IcdDetail.tsx`.
- Khung chi tiết hiện: tên vi/en, đường dẫn phân cấp (gồm cả tiểu khối cấp 1/2),
  hướng dẫn mã hóa WHO 2019, và các chip cờ an toàn.

### B4. CSS

Nối vào khối "Bổ sung sau bản chuyển sang Next.js" ở cuối `globals.css` (~dòng 2809);
override responsive đặt trong khối media query dòng 2506. Dùng lại `.card`,
`.transcriptpick` (hàng chọn được, dòng 2120-2144), `.icdrow*`, `.input`, `.field*`.

---

## Phase C — Thêm mã ICD thủ công vào note

### C1. Migration

Revision mới, `down_revision = "20260819_15"` (head hiện tại).

- Thêm cột `note_icd_suggestions.source`: `String(32) NOT NULL server_default
  'ai_suggested'`, CHECK in `('ai_suggested', 'clinician_added')`.
- Nới `ck_note_icd_suggestions_retrieval_mode_valid` để nhận thêm `'manual'`
  (constraint hiện chỉ cho `hybrid | trusted_lexical_exact | lexical_only |
  legacy_unknown` → insert mã thêm tay sẽ **fail constraint**).

Vì sao cần cột `source`: bảng hiện không có gì phân biệt mã do AI gợi ý với mã bác sĩ
tự nhập. Dự án nặng về grounding/truy vết (BL-025, ký duyệt khoá note), trộn chung là
mất dấu vết — và làm **sai luôn** số đo precision/recall của bộ truy xuất vì lẫn mã
người nhập.

### C2. Endpoint `POST /notes/{note_id}/icd-suggestions`

Thêm vào `src/api/notes.py`. Body: `{code: str}`.

- Gác: `get_accessible_note`, clinician-only, note phải còn `draft` (409 nếu đã ký,
  theo đúng cách endpoint decision đang làm).
- Tra mã từ catalog index → 404 nếu không có. Chặn `mortality_only` → 422 (dự án chỉ
  khám bệnh nhân sống).
- Lấy-hoặc-tạo dòng `IcdCode` theo đúng pattern `src/services/note_generation.py:196-200`.
  Viết helper nhỏ riêng cho đường thêm tay, **giữ nguyên `persist_icd_suggestions`** để
  đường ghi của AI không đổi một dòng nào.
- Trùng `uq_note_icd_suggestions_note_icd` → 409 "mã đã có trong note".
- **Ghi thẳng `status='accepted'`.** Đây là điểm chết người: lúc ký,
  `reject_pending_icd_suggestions()` (`src/api/notes.py:550`) lật **mọi** mã còn
  `suggested` thành `rejected`. Mã bác sĩ thêm tay mà để `suggested` sẽ bị loại âm
  thầm — bác sĩ thêm xong, ký, mã biến mất, không báo gì.
- Các trường còn lại: `source='clinician_added'`, `retrieval_mode='manual'`,
  `reliability='review_only'`, `rank=None`, `confidence=None`, `rationale=None`.
- Ghi audit chỉ nêu mã, theo mẫu ở `notes.py:502`.

Lưu ý: invariant "AI không bao giờ ghi `accepted`" (BL-054) vẫn giữ — nó nói về đường
ghi của AI, còn đây là hành động của bác sĩ. Test
`test_ai_never_produces_an_accepted_suggestion` dùng factory riêng nên không vỡ.

### C3. Frontend

- `frontend/components/dialogs/AddIcdDialog.tsx` — `<Modal>`, dùng lại đúng component
  tìm kiếm/cây của B3 qua prop `onPick` (`openOverlay` không trả về giá trị nên dialog
  phải tự gọi action hoặc nhận callback).
- Nút "Thêm mã ICD" ở đầu `IcdPanel.tsx`, ẩn khi `note.status === "approved"` (cùng
  điều kiện với các nút hiện có ở dòng 133).
- Action mới `addIcdCode(code)` trong `AppStateProvider.tsx`, viết theo đúng khuôn
  `decideIcd` (dòng 747-757): lấy note từ `workspaceRef`, POST, `toast(errorDetail)`
  khi lỗi, rồi gọi `refreshNoteExtras(note.id)`. Nhớ thêm vào **cả** object `useMemo`
  lẫn mảng dependency của nó.
- `lib/types.ts` — `IcdSuggestionItem` thêm `source`; `IcdPanel` hiện chip phân biệt
  mã do bác sĩ thêm.

### C4. Hiển thị cờ an toàn

Phân bố thực tế trong dữ liệu:

| Cờ | Số mã | Xử lý |
|---|---|---|
| `mortality_only` | 12 (0,1%) | Chặn ở phần thêm tay (cả server), vẫn tra cứu được |
| `not_allowed_as_primary` | 2.427 (15,3%) | Cảnh báo, không chặn |
| `requires_more_specific_code` | 2.119 (13,4%) | Cảnh báo, không chặn |
| `discouraged_as_primary` | 221 (1,4%) | Cảnh báo, không chặn |
| `female_specific` / `male_specific` | 931 / 143 | Chip thông tin |

Chặn cứng nhóm 15,3% sẽ cản bác sĩ trong ca hợp lệ; chỉ nhóm 12 mã tử vong là thật sự
ngoài phạm vi dự án.

---

## Kiểm chứng

1. **Cổng Phase 0 chạy lại** — `lexical_text` / `dense_text` / view giống hệt từng byte;
   bộ embedding vẫn `ready/active`, 64.391 view.
2. **Test backend** — `tests/test_api/test_icd_catalog.py` mới: dựng index nhỏ trong
   `tmp_path` (mẫu `tests/test_icd/test_lexical.py:6-16`), override
   `app.dependency_overrides[get_icd_catalog]`, chạy qua fixture `api` + `auth_headers`
   (`tests/conftest.py:109, 308`). Kèm test 401 khi chưa đăng nhập
   (mẫu `tests/test_api/test_routes.py:12`).
3. **Test thêm tay** — happy path; trùng mã → 409; note đã ký → 409; mã không tồn tại
   → 404; `mortality_only` → 422; và **test then chốt: mã thêm tay vẫn còn sau khi ký**
   (chốt chặn cái bẫy auto-reject).
4. **Test cũ vẫn xanh** — đặc biệt `tests/test_api/test_note_review.py`.
5. **Chạy thật** — `docker compose up -d`, để index tự dựng lại một lần, rồi kiểm:
   gõ `"benh ta"` không dấu ra `A00`; duyệt cây tới `A00.0`; thêm một mã vào note nháp
   rồi ký và xác nhận mã còn nguyên.

---

## Ngoài phạm vi

- **Mã `U13.9`**: file Excel gốc gõ nhầm thành `U13/9` (dấu `/` thay vì `.`) nên
  converter loại. Đây là 1 dòng duy nhất trong 15.844. Không vá — mọi cách vá đều tạo
  lệch giữa từ điển và bộ truy xuất, và mã dùng cho tình huống khẩn cấp vốn nên do
  người mã hóa chọn tay. Ghi chú lại, không sửa.
- **Tiểu khối trong cây**: 5.766 mã có tiểu khối cấp 1, 1.421 mã có cấp 2. Đã chốt
  không đưa vào cây (giữ 4 tầng), chỉ hiện ở khung chi tiết.
- Không đổi logic xếp hạng, truy xuất, hay bất kỳ prompt nào.
