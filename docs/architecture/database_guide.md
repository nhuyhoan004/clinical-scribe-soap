# Hướng dẫn CSDL Clinical Scribe SOAP — dành cho thành viên mới

Tài liệu này giải thích **11 bảng** của hệ thống: mỗi bảng để làm gì, ai được đụng
vào, và vì sao lại thiết kế như vậy.

| File | Vai trò |
|---|---|
| `docs/architecture/database_guide.md` | **File này** — giải thích, đọc trước |
| `docs/architecture/database_schema.dbml` | Sơ đồ đầy đủ, dán vào [dbdiagram.io](https://dbdiagram.io/d) để xem hình |
| `src/models/database.py` | Code thật đang chạy |

Toàn bộ 11 bảng mô tả trong tài liệu này đã có trong code, dựng qua 6 migration:

| Migration | Làm gì |
|---|---|
| `20260730_01_initial_clinical_schema.py` | 9 bảng gốc |
| `20260801_02_phi_boundary_and_recordings.py` | `recordings`, các CHECK và composite FK |
| `20260802_03_clinician_signoff.py` | Bỏ vai reviewer, ràng buộc ký duyệt |
| `20260802_04_auth_login_state.py` | `refresh_tokens` + trạng thái khoá đăng nhập |
| `20260804_05_append_only_audit_log.py` | Bỏ `audit_log_payloads`, audit thành PHI-free + append-only (BL-061) |
| `20260804_06_audit_log_hardening.py` | Khôi phục nhật ký xác thực, `changed_fields` có allow-list, đưa `action` về đúng quy ước |

Còn vài câu hỏi thiết kế chưa chốt — xem mục [Câu hỏi còn mở](#câu-hỏi-còn-mở) ở cuối.

---

## 1. Hai loại người dùng

Hệ thống có 2 role. Hiểu 2 role này là hiểu được 80% thiết kế.

| Role | Là ai | Làm gì |
|---|---|---|
| `clinician` | Bác sĩ khám bệnh | Tạo bệnh nhân, mở ca khám, upload ghi âm, sửa note nháp, duyệt/từ chối từng mã ICD, **tự ký note của ca khám mình phụ trách** |
| `admin` | IT vận hành hệ thống | Quản lý tài khoản, quản lý danh mục ICD, xem nhật ký, xem thống kê |

**Không có vai người duyệt thứ hai.** Bác sĩ khám ca nào thì tự rà soát và ký note của
ca đó — đúng như thực tế bệnh viện, và khớp với luồng đã vẽ trong
[`docs/design/ui-flow-wireframe.md`](../design/ui-flow-wireframe.md).

**HITL không hề bị suy giảm.** Hai lớp trong HITL là *AI* và *con người*, không phải
*bác sĩ A* và *bác sĩ B*. AI chỉ sinh ra bản nháp; chỉ con người mới ký. Điều thay đổi
là: trước đây quy trình 2 người tự nó đảm bảo "note đã duyệt thì chắc chắn có người
duyệt", giờ không còn ai đứng chắn nữa nên **ràng buộc đó phải nằm ở tầng CSDL** — xem
mục 4.1.

**Điểm quan trọng nhất về `admin`:** admin là vai **vận hành hệ thống**, không phải
vai lâm sàng. Admin **không được đọc nội dung bệnh án**. Toàn bộ thiết kế bảng audit
(mục 5) sinh ra từ ràng buộc này.

---

## 2. Bản đồ 11 bảng

```mermaid
erDiagram
    USERS ||--o{ REFRESH_TOKENS : phien_dang_nhap
    USERS ||--o{ PATIENTS : tao
    USERS ||--o{ ENCOUNTERS : bac_si
    PATIENTS ||--o{ ENCOUNTERS : co
    ENCOUNTERS ||--o{ RECORDINGS : ghi_am
    USERS ||--o{ RECORDINGS : upload
    RECORDINGS o|--o{ TRANSCRIPTS : boc_bang
    ENCOUNTERS ||--o{ TRANSCRIPTS : chua
    PATIENTS ||--o{ NOTES : so_huu
    ENCOUNTERS ||--o{ NOTES : ghi_nhan
    TRANSCRIPTS o|--o{ NOTES : nguon
    USERS ||--o{ NOTES : tac_gia_nguoi_duyet
    NOTES ||--o{ NOTE_VERSIONS : phien_ban
    USERS ||--o{ NOTE_VERSIONS : tao
    NOTES ||--o{ NOTE_ICD_SUGGESTIONS : co
    ICD_CODES ||--o{ NOTE_ICD_SUGGESTIONS : de_xuat
    USERS o|--o{ AUDIT_LOGS : thuc_hien
    NOTES o|--o{ AUDIT_LOGS : lien_quan
```

---

## 3. Từng bảng làm gì

### Nhóm A — Danh tính

#### `users`
Mọi người **đăng nhập** vào hệ thống: bác sĩ và quản trị.

- `email` là định danh đăng nhập (duy nhất).
- `hashed_password` — hash bcrypt/argon2. **Không bao giờ lưu mật khẩu gốc.**
- `role` — `clinician` hoặc `admin`.
- `is_active` — khoá tài khoản thay vì xoá. Đây không phải lời khuyên mà là cách
  duy nhất: CSDL **từ chối** xoá tài khoản đã từng viết note, ký note, hoặc để
  lại một dòng nào trong `audit_logs`.
- `failed_login_count`, `locked_until`, `last_login_at` — trạng thái khoá đăng
  nhập (BL-004: sai 5 lần thì khoá tạm 5 phút). Để trong CSDL vì backend chạy
  nhiều worker; đếm trong bộ nhớ tiến trình thì gửi request song song là bộ đếm
  chia đều ra và không bao giờ chạm ngưỡng.

> **Đây không phải bảng bệnh nhân.** Bệnh nhân không đăng nhập.

#### `refresh_tokens`
Mỗi dòng là một **phiên đăng nhập** đang mở (BL-004).

- `token_hash` — SHA-256 của chuỗi token, **không** lưu chuỗi gốc. Đọc trộm được
  bảng này cũng không có thứ gì để gửi lên `/auth/refresh`.
- `revoked_at` — đã thu hồi (đăng xuất, hoặc bị xoay vòng thay thế).
- `replaced_by_token_id` — token nào đã thay thế nó. Khác NULL mà token cũ vẫn
  được gửi lên nghĩa là **hai bên cùng giữ token** → hệ thống coi là bị đánh cắp,
  cắt toàn bộ phiên của người dùng đó và ghi `auth.refresh_reuse_detected` vào
  `audit_logs`.

Vì sao cần bảng này: access token cố tình để stateless (không tra CSDL, rẻ) nên
không thu hồi được trước hạn 15 phút. Nếu refresh token cũng stateless thì "đăng
xuất" chỉ là xoá token trong trình duyệt — bản sao trong tay người khác vẫn đổi
được access token mới suốt 7 ngày.

`ON DELETE CASCADE` ở đây là ngoại lệ có chủ đích giữa một schema toàn RESTRICT:
phiên đăng nhập không phải dữ liệu lâm sàng.

#### `patients`
Người **được khám**. Không có tài khoản, không đăng nhập.

- `patient_identifier` — mã hồ sơ bệnh án (MRN), duy nhất.
- `legal_name`, `date_of_birth`, `gender` — **dữ liệu PHI**, xem mục 6.
- `gender` cần cho chất lượng gợi ý ICD: không thể gợi ý chẩn đoán sản khoa cho bệnh nhân nam.

---

### Nhóm B — Một lần khám

Đây là dòng chảy chính. Đọc theo thứ tự:

```
encounters  →  recordings  →  transcripts  →  notes  →  note_icd_suggestions
 (ca khám)     (file ghi âm)   (văn bản)      (SOAP)      (mã ICD)
```

#### `encounters` — ca khám
Một buổi khám cụ thể: bệnh nhân nào, bác sĩ nào, lúc mấy giờ.
**Là gốc quy chiếu của mọi thứ bên dưới** — mọi ghi âm, transcript, note đều thuộc về một ca khám.

`status`: `open` (đang khám) → `closed` (xong) hoặc `cancelled` (huỷ).

#### `recordings` — file ghi âm
Metadata của file audio đã upload: nằm ở đâu, dài bao nhiêu, nặng bao nhiêu.

**Vì sao là bảng riêng mà không phải cột trong `transcripts`?**
File tồn tại *trước* khi có transcript. Upload xong ≠ bóc băng xong. Nếu nhét đường
dẫn file vào `transcripts`, ta phải tạo một dòng transcript rỗng chỉ để giữ đường dẫn.

`storage_uri` là cột quan trọng nhất: job ASR chạy nền cần nó để **thử lại khi lỗi**,
và BL-046 (xoá PHI) cần nó để biết file nào phải xoá khỏi đĩa.

#### `transcripts` — văn bản hội thoại
Nội dung ca khám dưới dạng chữ. Có **hai bản**:

| Cột | Là gì | Dùng khi nào |
|---|---|---|
| `raw_content` | Bản thô, đúng nguyên văn ASR trả về | Đối chiếu "máy nghe thấy gì" — bắt lỗi tên thuốc, liều lượng |
| `content` | Bản đã chuẩn hoá (BL-014) | Mọi thứ khác. **Span của BL-021/BL-051 trỏ vào chuỗi này** |

> ⚠️ **Cảnh báo cho người sửa code:** tính năng "click vào câu trong note → nhảy tới
> đoạn nguồn" (BL-051) hoạt động bằng vị trí ký tự `(start, end)` trong `content`.
> **Đổi logic chuẩn hoá là làm sai lệch toàn bộ vị trí đã lưu.**
> Đó là lý do có `normalizer_version`: nếu buộc phải đổi, cột này cho biết dòng nào
> cần tính lại — và `raw_content` cho phép tính lại thật.

`processing_status`: `pending` (đang chờ ASR) → `ready` hoặc `failed`.

#### `notes` — bệnh án SOAP
Sản phẩm chính. Bốn phần theo chuẩn SOAP:

| Cột | Nghĩa |
|---|---|
| `subjective` | Chủ quan — bệnh nhân kể gì |
| `objective` | Khách quan — khám và xét nghiệm thấy gì |
| `assessment` | Đánh giá — chẩn đoán |
| `plan` | Kế hoạch — điều trị, theo dõi |

**Quy trình duyệt** (`status`) — chỉ 2 trạng thái, không có bước trung gian:
```
draft ──(bác sĩ rà soát rồi ký)──> approved
```
AI chỉ tạo ra `draft`. Chuyển sang `approved` là hành động của con người, và CSDL
bắt buộc phải kèm `signed_by_user_id` + `signed_at` (mục 4.1).

`signed_at` là thời điểm ký. Không dùng `updated_at` thay thế được vì cột đó đổi
mỗi lần sửa note.

`note_type` phân biệt bản đầu (`initial`) / theo dõi (`follow_up`) / bổ sung
(`addendum`) / sửa lỗi (`correction`). Cần vì một ca khám có thể có nhiều note, mà
sắp theo thời gian tạo thì không đủ — bản bổ sung tạo sau nhưng không thay thế bản gốc.

> **Vì sao S/O/A/P là 4 cột TEXT chứ không phải 4 bảng con?**
> Có người sẽ đề xuất bẻ nhỏ thành `chief_complaint`, `vital_signs`, `medications`…
> Chúng tôi cố ý không làm: chuỗi bảng 1:1 khiến đọc 1 note tốn nhiều lần JOIN mà
> không được lợi gì so với cột. Nếu cần cấu trúc, dùng JSONB. Danh sách trường con
> thuộc về state schema của LangGraph (BL-020), không thuộc về DDL.

#### `note_versions` — lịch sử phiên bản
Mỗi lần note được sửa, chụp lại một bản vào đây. **Chỉ ghi thêm, không bao giờ sửa/xoá.**

Phục vụ 2 tính năng: xem lịch sử (BL-057) và so sánh "AI viết gì vs bác sĩ sửa thành gì" (BL-052).

`content_snapshot` (JSONB) **chứa PHI** — xem mục 6.

---

### Nhóm C — Mã bệnh ICD

#### `icd_codes` — danh mục
Bộ mã ICD-10 **mô phỏng** (BL-031), không phải dữ liệu y tế thật. Tra cứu: mã → mô tả.

Đây là **bảng duy nhất không chứa PHI**, nên cũng là bảng duy nhất admin được toàn quyền ghi.

#### `note_icd_suggestions` — AI gợi ý mã cho note
Nối `notes` ↔ `icd_codes`, kèm:
- `confidence` — AI tự tin bao nhiêu
- `rationale` — vì sao gợi ý mã này (⚠️ trích từ nội dung note → **chứa PHI**)
- `status` — `suggested` → bác sĩ `accepted` hoặc `rejected` (BL-054)

> Bác sĩ duyệt **từng mã một**, không phải duyệt cả cụm.

---

### Nhóm D — Nhật ký

#### `audit_logs` — ai làm gì lúc nào
Bảng duy nhất của nhật ký (trước BL-061 có thêm `audit_log_payloads`, xem mục 5).

| Cột | Nghĩa |
|---|---|
| `actor_user_id` | Ai làm — `ON DELETE RESTRICT`, xoá user có nhật ký là bị từ chối |
| `action` | Làm gì — chuỗi trong danh sách hữu hạn, xem bên dưới |
| `target_type`, `target_id` | Tác động lên đối tượng nào |
| `note_id` | FK riêng sang `notes` để tra "mọi việc từng làm với note này" bằng index |
| `ip_address` | Địa chỉ IP của người thao tác |
| `changed_fields` | **Tên mục** đã sửa (`text[]`), không bao giờ là giá trị |
| `payload_hash` | Chữ ký HMAC-SHA256 của cả dòng — xem mục 5 |
| `created_at` | Lúc nào |

`action` chỉ nhận 12 giá trị, ép bằng CHECK constraint:

```
encounter.create   agent.run       note.edit       icd.approve
icd.reject         note.sign       system.migration
auth.login_succeeded   auth.login_failed   auth.login_locked
auth.logout            auth.refresh_reuse_detected
```

> **5 giá trị `auth.*` không phải để trang trí.** Nhật ký chỉ ghi việc *thành công*
> là nhật ký vô dụng về mặt bảo mật: đăng nhập **thất bại** mới là thứ cho thấy có
> người đang dò mật khẩu, và `auth.refresh_reuse_detected` là **tín hiệu duy nhất**
> cho biết một refresh token đang tồn tại ở hai nơi cùng lúc.

Hai cột `legacy_action` và `legacy_metadata` là **vùng đóng băng**: chúng chỉ chứa
sự kiện có từ trước BL-061 (chi tiết ở mục 5). Ứng dụng không bao giờ ghi vào đó và
API admin không trả chúng ra.

---

## 4. Phân quyền theo role

`C` tạo · `R` đọc · `U` sửa · `D` xoá · `—` không truy cập
**(mình)** = chỉ dữ liệu do chính mình tạo

| Bảng | clinician | admin |
|---|---|---|
| `users` | R (chính mình) | **C R U D** |
| `refresh_tokens` | *(hệ thống ghi)* R **(mình)** | **—** |
| `patients` | C R U **(mình)** | R *metadata, không PHI* |
| `encounters` | C R U **(mình)** | R *metadata* |
| `recordings` | C R D **(mình)** | R *metadata* + **D** (BL-046) |
| `transcripts` | C R U **(mình)** | **—** |
| `notes` | C R U **(mình)**<br>`draft` → `approved` (ký) | **—** *(chỉ đếm)* |
| `note_versions` | C *(tự sinh)* R **(mình)** | R *metadata, không nội dung* |
| `icd_codes` | R | **C R U D** |
| `note_icd_suggestions` | R + đề xuất + accept/reject | R *trừ `rationale`* |
| `audit_logs` | *(hệ thống ghi)* — | **R** *(`GET /api/v1/audit-logs`)* |

### 4.1 Ba ràng buộc giữ chữ ký khỏi bị làm giả

Bỏ vai người duyệt thứ hai đồng nghĩa với việc mất đi hàng rào con người. Ba ràng buộc
sau thay thế nó, và chúng nằm trong **chính CSDL** — không phụ thuộc vào việc code có
viết đúng hay không:

| Ràng buộc | Chặn điều gì |
|---|---|
| `ck_notes_signoff_complete`<br>`status='approved'` ⟺ có `signed_by_user_id`, **và** `status='approved'` ⟺ có `signed_at` | Note *đã duyệt* mà không ai ký / không rõ ký lúc nào — **và ngược lại**: note chưa duyệt mà lại còn sót chữ ký cũ |
| `fk_notes_encounter_signer_encounters`<br>`(encounter_id, signed_by_user_id)` → `encounters(id, clinician_id)` | Bác sĩ khác ký bệnh án không phải của mình |
| `notes.signed_by_user_id` `ON DELETE RESTRICT` + index riêng | Xoá tài khoản làm chữ ký bốc hơi trong khi note vẫn *đã duyệt*; index để việc kiểm tra này không phải quét toàn bảng |

Ràng buộc đầu tiên viết thành **2 mệnh đề `⟺` tách riêng**, không gộp chung một vế
bằng AND — gộp lại sẽ chỉ khoá được chiều "approved mà thiếu chữ ký", còn chiều
"chưa approved mà lại có sẵn chữ ký sót lại" sẽ lọt qua.

Ràng buộc thứ hai dùng thủ thuật giống các bất biến liên bảng khác trong schema này:
thêm `UNIQUE(id, clinician_id)` trên `encounters` để làm đích cho một khoá ngoại ghép.
Vì `signed_by_user_id` cho phép NULL, quy tắc MATCH SIMPLE của SQL bỏ qua kiểm tra khi
note chưa ký — đúng hành vi mong muốn: **chưa ký thì không kiểm, đã ký thì bắt buộc khớp.**

Tên cột là `signed_by_user_id`, không phải `reviewer_id` — đổi tên theo migration
`20260802_03` vì vai "reviewer" không còn tồn tại, cột giờ nghĩa là "người đã ký".

> Đây cũng là câu trả lời cho *"lấy gì chứng minh AI không tự duyệt bệnh án?"* — thứ
> đáng chỉ vào khi trình bày ràng buộc C1.

---

## 5. Vì sao nhật ký chỉ còn một bảng

Đây là quyết định thiết kế cần giải thích, vì lịch sử của nó nằm rải trong git.

### Vấn đề

Admin cần đọc nhật ký để thanh tra ("ai sửa gì lúc nào"). Nhưng nhật ký nếu ghi đầy đủ
sẽ trông thế này:

> *8h47 — BS. Lan sửa note #123*
> *Trước: "Bệnh nhân nam 46 tuổi, HIV dương tính…"*
> *Sau: "Bệnh nhân nam 46 tuổi, HIV dương tính, đang điều trị ARV…"*

Nghĩa là **admin mở nhật ký ra là đọc được nguyên văn bệnh án** — dù ta đã chặn admin
ở màn hình note. Cửa trước khoá, cửa sau mở toang.

### Cách làm cũ (BL-003) và vì sao bỏ

Thiết kế ban đầu tách làm hai: `audit_logs` (sổ mỏng, admin đọc được) và
`audit_log_payloads` (sổ dày chứa giá trị trước/sau, admin không được đọc).

Vấn đề là **tách bảng chỉ tạo ra ranh giới, không tạo ra kiểm soát**. Nếu app dùng
một connection string duy nhất cho mọi endpoint thì code admin vẫn `SELECT` được bảng
kia như thường; ranh giới chỉ có thật khi tồn tại hai DB role riêng, mà điều đó chưa
bao giờ được làm.

BL-061 chọn đường ngắn hơn và chắc hơn: **không lưu PHI trong nhật ký nữa**. Không có
gì để rò thì không cần GRANT/REVOKE để canh.

### Cách làm hiện tại

`audit_logs` chỉ chứa metadata (bảng cột ở mục 3). Bốn cơ chế giữ nó đúng vai:

**1. Không có chỗ nào nhét được nội dung.** Không còn cột JSON tự do. Cột duy nhất
nhận danh sách là `changed_fields`, và nó bị CHECK ép chỉ nhận **tên mục**:

```sql
CHECK (changed_fields IS NULL OR changed_fields <@ ARRAY[
  'subjective','objective','assessment','plan',
  'status','note_type','signed_at','signed_by_user_id']::text[])
```

Nhờ vậy admin vẫn trả lời được *"BS. Lan đã sửa mục nào"* mà không đọc được nội dung —
và lần này là CSDL ép, không phải quy ước mà rồi có người sẽ phá.

**2. `payload_hash` là HMAC, không phải SHA-256 trần.** Điểm này dễ làm sai: mọi trường
đem ra băm đều đã nằm plaintext ngay trên chính dòng đó, nên một digest thường sẽ *tính
lại được* bởi đúng kẻ vừa sửa dòng — tức là chứng minh được đúng con số không. Khoá HMAC
nằm ở biến môi trường (`AUDIT_HMAC_SECRET`, mặc định suy ra từ `JWT_SECRET_KEY`), **không
nằm trong CSDL**, nên chỉ quyền ghi Postgres thôi thì không nguỵ tạo nổi một dòng. Chữ ký
phủ cả `ip_address` và `created_at` — bỏ hai cột đó ra là cho sửa tự do đúng thứ kẻ xâm
nhập muốn sửa. Hàm `audit_event_is_intact()` trong `src/services/audit.py` dùng để kiểm.

**3. Append-only ở tầng CSDL.** Trigger `trg_audit_logs_append_only` từ chối mọi `UPDATE`
và `DELETE` với `SQLSTATE 55000`, kể cả từ chính ứng dụng.

> ⚠️ Trigger này là lý do `audit_logs.actor_user_id` phải là `ON DELETE RESTRICT` chứ
> **không** được là `SET NULL`: `SET NULL` phát ra một UPDATE lên `audit_logs`, trigger
> chặn, và lệnh xoá user sẽ hỏng với một lỗi chẳng ai đoán ra. Tài khoản vốn dĩ bị vô
> hiệu hoá bằng `is_active`, không xoá — nên RESTRICT mới là thứ nói đúng luật thật.

**4. Chỉ admin đọc.** `GET /api/v1/audit-logs` có `require_roles(UserRole.ADMIN)`, chỉ
đọc và lọc theo actor / note / action.

### Hai cột đóng băng

`legacy_action` và `legacy_metadata` giữ nguyên văn các sự kiện ghi **trước** BL-061.

Chúng tồn tại vì một nguyên tắc: **một cuốn sổ audit tự ghi đè lịch sử của chính nó thì
tệ hơn là không có sổ.** Migration `20260802_03` từng ghi vào nhật ký đúng những note nào
bị gỡ chữ ký và chữ ký đó của ai (`previous_reviewer_id`) — nếu làm phẳng hết tên sự kiện
cũ về một giá trị và xoá cột metadata thì dấu vết đó biến mất vĩnh viễn, không downgrade
lại được.

CHECK `legacy_metadata_only_on_legacy_rows` chặn dòng mới mượn `legacy_metadata` làm chỗ
nhét JSON tự do:

```sql
CHECK (legacy_metadata IS NULL OR legacy_action IS NOT NULL)
```

### Với `note_versions` thì vẫn cần cấp quyền theo cột

Vì tách cột JSONB ra khỏi bảng đó sẽ phá vỡ đường truy vấn của BL-057:

```sql
GRANT SELECT (id, note_id, created_by_user_id, version_number, created_at)
  ON note_versions TO app_admin;
```

> **Đừng ghi vào tài liệu rằng "đã có kiểm soát truy cập" cho tới khi role này tồn tại
> thật.** Dự án này đã có một tiền lệ hỏng đúng kiểu đó: `database_erd.md` viết *"tầng
> service sẽ kiểm tra"* trong khi `src/services/` chỉ có `llm.py` — tức là thực tế không
> có gì kiểm tra cả.

---

## 6. Cột nào chứa PHI

PHI = thông tin y tế định danh được bệnh nhân. Các cột sau **không được** cấp cho
`app_admin`, và cần được xử lý trong BL-046 (xoá/ẩn danh theo yêu cầu):

| Bảng | Cột |
|---|---|
| `patients` | `legal_name`, `date_of_birth` |
| `transcripts` | `raw_content`, `content` |
| `notes` | `subjective`, `objective`, `assessment`, `plan` |
| `note_versions` | `content_snapshot`, `change_reason` |
| `note_icd_suggestions` | `rationale` |
| `recordings` | file trên đĩa tại `storage_uri` *(không phải cột, nhưng phải xoá)* |

`audit_logs` **không** nằm trong bảng này: đó là kết quả của BL-061 và là bất biến phải
giữ. `change_reason` giờ là chỗ dễ rò rỉ nhất còn lại vì nó là text tự do.

---

## 7. Quy ước chung

| Quy ước | Nội dung | Lý do |
|---|---|---|
| **Khoá chính** | UUID, không phải số tăng dần | Không lộ số lượng bệnh nhân/note qua URL |
| **Thời gian** | `timestamptz`, `created_at` + `updated_at` tự động | Có `TimestampMixin` trong `src/db/base.py` |
| **Xoá** | `RESTRICT` mặc định | Dữ liệu lâm sàng không được biến mất âm thầm. `CASCADE` chỉ cho dữ liệu con thuần tuý (`note_versions`, `note_icd_suggestions`) |
| **Append-only** | `note_versions`, `audit_logs`, `recordings` | Không `UPDATE`, không `DELETE`. Sửa = thêm dòng mới. Riêng `audit_logs` có trigger ép ở tầng CSDL |
| **Trạng thái** | `VARCHAR` + `CHECK`, **trừ** `notes.status` dùng native enum | `CHECK` sửa bằng 1 lệnh; native enum **không xoá được giá trị** đã thêm. `notes.status` là workflow lõi theo yêu cầu sản phẩm, ổn định → dùng enum. `audit_logs.action` từng dùng enum native ở bản đầu của BL-061 và đã đưa về `CHECK` — danh sách action là thứ còn dài ra theo từng workflow |
| **Tên index** | Theo `NAMING_CONVENTION` trong `src/db/base.py` | Alembic autogenerate cần để so khớp |

### Composite FK — thứ dễ gây bối rối nhất

Bạn sẽ thấy vài chỗ có **hai đường FK** giữa cùng một cặp bảng. Không phải thừa.

Ví dụ: `notes` có `patient_id` và `encounter_id`, mỗi cột trỏ tới bảng riêng. Nhưng
không gì ngăn được tình huống **note gán cho bệnh nhân A, còn ca khám lại của bệnh nhân B**.
Hai FK riêng lẻ đều hợp lệ, mà dữ liệu thì sai.

Sửa bằng cách thêm một FK ghép:

```
notes.(encounter_id, patient_id)  →  encounters.(id, patient_id)
```

Đó là lý do `encounters` có `UNIQUE(id, patient_id)` — nhìn thì thừa (vì `id` đã là
khoá chính) nhưng nó là **đích** cho FK ghép ở trên.

Ba bất biến được khoá theo cách này:

1. Note phải cùng bệnh nhân với ca khám của nó
2. Transcript nguồn của note phải thuộc chính ca khám đó
3. File ghi âm nguồn của transcript phải thuộc chính ca khám đó

Nếu (2) hoặc (3) vỡ → tính năng "click câu → nhảy tới nguồn" (BL-051) sẽ trỏ sang
ca khám của **bệnh nhân khác**.

---

## Migration

Mọi migration dùng `op.create_table()` / `op.add_column()` / `op.create_check_constraint()`
tường minh (không dùng `Base.metadata.create_all()`), nên `alembic revision --autogenerate`
sau này so khớp đúng với `src/models/database.py` mà không sinh diff giả. Tên mọi
constraint đặt theo `NAMING_CONVENTION` trong `src/db/base.py`.

```bash
alembic upgrade head      # dựng đủ 11 bảng
alembic downgrade base    # gỡ sạch, kể cả enum note_status
```

> `20260804_06` cố tình viết được cho **hai điểm xuất phát** (có/không có enum
> `audit_action`), vì `20260804_05` bị sửa lại sau khi đã có người áp dụng bản cũ.
> Đó là lý do nó dùng `IF EXISTS` / `IF NOT EXISTS` — không phải DDL đoán mò.

---

## Câu hỏi đã chốt

| Câu hỏi | Chốt ở đâu | Kết luận |
|---|---|---|
| BL-004 dùng JWT stateless hay có bảng phiên/refresh token? | BL-004, migration `20260802_04` | **Lai**: access token stateless sống 15 phút, refresh token có dòng trong `refresh_tokens` (xoay vòng + thu hồi được). Lý do đầy đủ ở `docs/evidence/BL-004.md` |
| Nhật ký tách hai bảng hay một? | BL-061, migration `20260804_05` | **Một bảng, không chứa PHI.** Tách bảng chỉ là ranh giới trên giấy khi chưa có hai DB role — xem mục 5 |
| Nhật ký có ghi sự kiện đăng nhập không? | BL-061, migration `20260804_06` | **Có, 5 loại `auth.*`.** Nhật ký chỉ ghi việc thành công thì không phát hiện được dò mật khẩu hay token bị đánh cắp |
| Note đã có dòng trong `audit_logs` thì xoá được không? | `audit_logs.note_id` `ON DELETE RESTRICT` + trigger append-only | **Không xoá cứng được, và đó là chủ ý.** BL-046 vì vậy phải làm theo hướng **ẩn danh / xoá nội dung tại chỗ**, không phải `DELETE` dòng note |

## Câu hỏi còn mở

| Câu hỏi | Chặn gì | Ai quyết |
|---|---|---|
| Span (vị trí trích dẫn) lưu bảng riêng hay nhét vào `note_versions.content_snapshot`? | BL-021 (S2) | AI1, cần chốt **trước** khi S2 bắt đầu |
| Bump `normalizer_version` → tái sinh span tại chỗ hay tạo transcript mới? | BL-051 | Quyết cùng BL-021 |
| Cơ chế khoá note đã ký (`signed_at`) | BL-055/BL-056 (S4) | DEV, phụ thuộc thiết kế HITL |
| Bảng knowledge base cho RAG có nguồn | BL-032/BL-033 (S3) | AI2, cần `CREATE EXTENSION vector` trước |
| Chính sách lưu trữ nhật ký: trigger cấm `DELETE` nên `audit_logs` không bao giờ dọn được | Vận hành dài hạn | DEV + PO |
