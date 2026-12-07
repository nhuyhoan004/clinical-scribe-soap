# UI Flow & Wireframe — Clinical Scribe SOAP

> Phiên bản: 2026-08-01 · Phạm vi: luồng bác sĩ soạn và ký duyệt Clinical Note SOAP.
>
> Đây là wireframe chức năng (low-fidelity), không phải thiết kế visual cuối. Mọi dữ liệu minh hoạ đều là dữ liệu giả lập.

## 1. Mục tiêu UX và nguyên tắc an toàn

Người dùng chính là **bác sĩ (clinician)**. Họ phải có thể chuyển transcript của một ca khám thành note SOAP có cấu trúc, kiểm tra nguồn, tự chỉnh nội dung, duyệt từng mã ICD tham khảo và **chỉ ký khi đã tự rà soát**.

Các quy tắc không được vi phạm trong UI:

- Luôn hiển thị `BẢN NHÁP — cần bác sĩ rà soát trước khi lưu/ký` khi note chưa được ký.
- AI chỉ tóm tắt dữ liệu có trong transcript; mục không có bằng chứng hiển thị `Chưa ghi nhận` thay vì tự điền.
- Mọi ICD là `Tham khảo`; người dùng phải xác nhận hoặc bỏ từng gợi ý trước khi ký.
- Ký duyệt là một thao tác xác nhận có chủ đích. Note `approved` bị khoá; sửa tiếp phải tạo phiên bản/addendum, không ghi đè.
- Chỉ hiển thị PHI cần thiết cho ca khám hiện tại; không đặt PHI trong toast, URL, hay màn hình audit tổng hợp.

## 2. Information architecture

```mermaid
flowchart TB
    A[Đăng nhập] --> B[Danh sách ca khám]
    B --> C[Tạo ca khám]
    B --> D[Chi tiết ca khám]
    C --> D
    D --> E[Nhập transcript]
    E --> F[Tạo bản nháp SOAP]
    F --> G[Review note]
    G --> H[Kiểm chứng nguồn transcript]
    G --> I[Duyệt ICD tham khảo]
    G --> J[Chỉnh sửa thủ công]
    H --> G
    I --> G
    J --> G
    G --> K{Checklist hoàn tất?}
    K -->|Chưa| G
    K -->|Rồi| L[Ký duyệt]
    L --> M[Note đã ký / khoá]
    M --> N[Phiên bản & xuất PDF]
```

| Khu vực | Mục đích | Trạng thái chính |
|---|---|---|
| Danh sách ca khám | Tìm, tạo và mở encounter | open, closed, cancelled |
| Chi tiết ca khám | Quản lý dữ liệu đầu vào theo encounter | chưa có / transcript ready |
| Review SOAP | HITL editor, checklist, ICD và bằng chứng | draft |
| Note đã ký | Xem bản bất biến, lịch sử và xuất bản | approved |
| Audit (admin) | Tra cứu sự kiện, không hiển thị payload PHI | read-only |

## 3. Luồng người dùng chính

```mermaid
sequenceDiagram
    actor BS as Bác sĩ
    participant UI as Web app
    participant API as FastAPI
    participant AG as Agent

    BS->>UI: Tạo/mở ca khám và dán transcript
    UI->>API: Lưu encounter + transcript
    API-->>UI: Transcript ready
    BS->>UI: Chọn “Tạo bản nháp SOAP”
    UI->>API: Yêu cầu tạo note
    API->>AG: extract → SOAP → missing fields → ICD
    AG-->>API: Draft + source spans + checklist + ICD suggestions
    API-->>UI: Hiển thị Review SOAP (BẢN NHÁP)
    BS->>UI: Kiểm nguồn, sửa note, duyệt/bỏ ICD
    BS->>UI: Xác nhận checklist và ký duyệt
    UI->>API: Lưu version + approve note + audit event
    API-->>UI: Note approved, editor bị khoá
```

### Nhánh và trạng thái ngoại lệ

| Điểm quyết định | Hành vi UI |
|---|---|
| Transcript trống hoặc chưa `ready` | Vô hiệu nút tạo note; nêu rõ dữ liệu cần bổ sung. |
| Agent không đủ thông tin | Vẫn tạo draft nếu có thể; checklist và `Chưa ghi nhận` được đưa lên đầu luồng review. |
| Agent gặp lỗi | Giữ nguyên transcript; hiển thị lỗi không chứa PHI, nút thử lại và đường quay về chi tiết ca khám. |
| Có nội dung không có nguồn | Đánh dấu `Cần kiểm chứng`; click sẽ mở transcript đúng đoạn để bác sĩ quyết định sửa/xoá/giữ. |
| ICD chưa xử lý | Không cho ký; hướng dẫn “Xác nhận” hoặc “Bỏ qua” từng mã. |
| Note đã ký | Chỉ đọc; CTA chính là `Tạo addendum` (khi tính năng sẵn sàng), không phải `Chỉnh sửa`. |

## 4. Wireframes desktop

### 4.1 Danh sách ca khám

```text
+--------------------------------------------------------------------------------+
| Logo Clinical Scribe SOAP                 [Tìm theo mã ca]  BS. Minh ▾     |
+----------------------+---------------------------------------------------------+
| CA KHÁM              | Ca khám                                  [+ Tạo ca khám]|
| • Tất cả             |---------------------------------------------------------|
| • Đang mở            | Hôm nay                                                |
| • Đã ký              | Mã ca       Bệnh nhân*       Loại       Trạng thái  >  |
|                      | ENC-024     BN-024 / A.N.   Khám mới    Đang mở      >  |
|                      | ENC-023     BN-023 / T.H.   Tái khám    Đã ký        >  |
|                      |                                                         |
|                      | *Hiển thị định danh tối thiểu theo quyền truy cập.      |
+----------------------+---------------------------------------------------------+
```

### 4.2 Tạo ca khám và nhập transcript

```text
+--------------------------------------------------------------------------------+
| ‹ Ca khám                         Tạo ca khám                                 |
+--------------------------------------------------------------------------------+
| Thông tin ca khám                                                            |
| Mã bệnh nhân [________________]  Loại khám [Khám mới ▾]  Thời điểm [____]     |
|                                                                                |
| Transcript buổi khám                                                         |
| (•) Dán văn bản   ( ) Tải tệp .txt        [Ghi âm — sắp có]                  |
| +----------------------------------------------------------------------------+ |
| | Bác sĩ: ...                                                               | |
| | Bệnh nhân: ...                                                            | |
| |                                                                            | |
| +----------------------------------------------------------------------------+ |
| 0 / 5.000 ký tự                                      [Lưu nháp] [Tạo ca khám] |
+--------------------------------------------------------------------------------+
```

Sau khi transcript lưu thành công, màn hình chi tiết encounter hiển thị CTA nổi bật `Tạo bản nháp SOAP`. Nếu hệ thống chuẩn hoá dữ liệu, giữ nguyên bản gốc và cho xem thông tin “Transcript đã sẵn sàng”.

### 4.3 Review SOAP — màn hình trung tâm của HITL

```text
+--------------------------------------------------------------------------------+
| ‹ ENC-024 / BN-024              BẢN NHÁP • chưa ký              [Lưu nháp]   |
| AI tổng hợp từ transcript; không thay thế đánh giá chuyên môn.                 |
+-------------------------------+---------------------------+--------------------+
| SOAP editor                   | Checklist & ICD           | Transcript nguồn   |
|-------------------------------|---------------------------|--------------------|
| [S] Subjective                | THIẾU THÔNG TIN (2)       | Tìm trong nguồn 🔎 |
| ⎮ Đau đầu 2 ngày.             | ☐ Dị ứng: chưa ghi nhận   | 10:02 Bệnh nhân:   |
| ⎮ [câu có nguồn ✓]            | ☐ Sinh hiệu: chưa ghi nhận| “Tôi đau đầu...”   |
|                               |                           |                    |
| [O] Objective                 | ICD THAM KHẢO             | 10:05 Bác sĩ:      |
| ⎮ Chưa ghi nhận               | G44.209 ... [Xác nhận]   | “Không sốt...”     |
|                               | R51.9   ... [Bỏ qua]      |                    |
| [A] Assessment                | Xác nhận 1 · Bỏ 0         | đoạn đang được     |
| ⎮ [Cần kiểm chứng ⚠]          |                           | tham chiếu được    |
|                               | [Xem giới hạn ICD]        | highlight          |
| [P] Plan                      |                           |                    |
| ⎮ Chưa ghi nhận               |                           |                    |
|                               |                           |                    |
| [↶ Hoàn tác] [Lưu thay đổi]   |                           |                    |
+-------------------------------+---------------------------+--------------------+
| ① Rà soát SOAP  ② Xử lý checklist  ③ Duyệt ICD  ④ [Ký duyệt note] (disabled) |
+--------------------------------------------------------------------------------+
```

**Tương tác then chốt:** click câu có biểu tượng nguồn trong editor sẽ cuộn và highlight đoạn transcript tương ứng ở panel phải. Click lại transcript có thể làm nổi câu SOAP liên quan. Không tự động thay đổi nội dung note sau khi bác sĩ đã sửa.

### 4.4 Xác nhận ký duyệt

```text
+-------------------------------- Ký duyệt note --------------------------------+
| Bạn xác nhận đã tự rà soát bản ghi này. AI chỉ tạo bản nháp dựa trên transcript. |
|                                                                                |
| ✓ Tôi đã kiểm tra nội dung SOAP và các mục “Chưa ghi nhận”.                    |
| ✓ Tôi đã rà soát ICD; mã không chọn sẽ mặc định bị bỏ khi ký.                 |
|                                                                                |
| Sau khi ký, note sẽ bị khoá; chỉnh sửa sau này tạo một phiên bản/addendum.     |
|                                              [Huỷ]  [Ký duyệt và khoá note]   |
+--------------------------------------------------------------------------------+
```

Chỉ bật CTA ký khi đủ điều kiện: có thay đổi đã lưu và checklist đã được bác sĩ xác nhận. Khi ký, mọi ICD còn `suggested` được chuyển thành `rejected` trong cùng transaction.

### 4.5 Note đã ký

```text
+--------------------------------------------------------------------------------+
| ‹ ENC-024 / BN-024                 ĐÃ KÝ • 01/08/2026 10:42                  |
| Người ký: BS. Minh                                                [Xuất PDF]  |
+---------------------------------------------+----------------------------------+
| SOAP (chỉ đọc)                              | Lịch sử & Audit                  |
| S  ...                                      | v3  Ký duyệt       10:42         |
| O  ...                                      | v2  Sửa Plan       10:39         |
| A  ...                                      | v1  AI tạo nháp    10:31         |
| P  ...                                      | [So sánh phiên bản]              |
|                                             |                                  |
| ICD đã xác nhận: ...                        | [Tạo addendum] (khi sẵn sàng)    |
+---------------------------------------------+----------------------------------+
```

## 5. Component và dữ liệu UI

| Component | Dữ liệu cần | Hành vi / ràng buộc |
|---|---|---|
| `EncounterList` | `Encounter`, patient identifier tối thiểu | Lọc theo trạng thái; không lộ dữ liệu nhạy cảm trong preview. |
| `TranscriptInput` | `Transcript.raw_content`, `content`, `processing_status` | Dán/tải; không gửi yêu cầu agent khi chưa ready. |
| `SoapEditor` | `Note.subjective/objective/assessment/plan`, source spans | Sửa 4 khối độc lập, autosave hoặc nút lưu rõ ràng. |
| `MissingChecklist` | output missing-field checker | Hiển thị rõ field thiếu; hành động “đã kiểm tra” do bác sĩ thực hiện. |
| `IcdSuggestionList` | `NoteIcdSuggestion`, `IcdCode`, rationale, source | Bác sĩ chủ động accept mã phù hợp; mã không chọn mặc định reject khi ký; luôn gắn nhãn tham khảo. |
| `EvidencePanel` | transcript + offsets từ extractor | Highlight hai chiều với SOAP; không tạo bằng chứng mới. |
| `ApprovalDialog` | `Note.status`, checklist/ICD completion | Là chốt HITL; gọi API tạo `NoteVersion` và audit event. |
| `VersionTimeline` | `NoteVersion`, `AuditLog` metadata | Read-only; admin chỉ xem metadata audit, không payload PHI. |

## 6. State model và quyền

Chỉ còn 2 trạng thái. Không có vai người duyệt thứ hai nên không có bước "gửi duyệt" —
bác sĩ phụ trách ca khám tự rà soát rồi ký.

```mermaid
stateDiagram-v2
    [*] --> draft: Agent tạo bản nháp
    draft --> draft: Sửa SOAP / xử lý ICD / kiểm nguồn
    draft --> approved: Bác sĩ phụ trách ký duyệt hợp lệ
    approved --> [*]: Khoá note
```

| Vai trò | Quyền ở các màn hình |
|---|---|
| Clinician | Tạo encounter/transcript, tạo draft, sửa, quyết định ICD, ký note do mình phụ trách, xem version liên quan. |
| Admin | Tra cứu audit metadata PHI-free và quản trị hệ thống; không xem nội dung bệnh án. |

CSDL từ chối thao tác ký nếu thiếu người ký, thiếu thời điểm ký, hoặc người ký không
phải bác sĩ phụ trách ca khám — xem
[`database_guide.md` mục 4.1](../architecture/database_guide.md#41-ba-ràng-buộc-giữ-chữ-ký-khỏi-bị-làm-giả).
Giao diện nên chặn trước để báo lỗi thân thiện, nhưng ràng buộc thật nằm ở CSDL.

## 7. Responsive và accessibility

- Desktop (≥ 1280px): layout ba panel ở màn Review để source verification diễn ra trong cùng ngữ cảnh.
- Tablet (768–1279px): editor chiếm vùng chính; Checklist/ICD và Transcript thành panel có tab.
- Mobile: hỗ trợ xem, tra cứu và chỉnh nhỏ; luồng ký note nên cảnh báo cần màn hình đủ lớn nếu không thể hiển thị bằng chứng cạnh nhau.
- Không chỉ dùng màu cho trạng thái: `BẢN NHÁP`, `Chưa ghi nhận`, `Cần kiểm chứng`, `Đã ký` đều có nhãn chữ và icon.
- Thao tác accept/reject ICD, save, ký duyệt dùng button có tên rõ ràng, focus state và xác nhận bằng toast không chứa PHI.

## 8. Definition of done cho phần UI

- Bác sĩ hoàn thành được luồng từ encounter có transcript đến note đã ký mà không có lối tắt bỏ qua review.
- SOAP hiển thị đủ bốn khối; thông tin thiếu không bị biến thành dữ liệu giả.
- ICD không bao giờ được tự chấp nhận; mã bác sĩ không chọn được ghi là `rejected` khi ký.
- Câu SOAP có nguồn cho phép mở đúng vị trí transcript; nội dung không có nguồn có cảnh báo rõ.
- Sau khi ký, editor là read-only và lịch sử có ít nhất sự kiện tạo draft, lưu chỉnh sửa, ký duyệt.
- UI có loading, empty, error states; thông báo lỗi và audit preview không làm lộ PHI.

## 9. Phân kỳ triển khai theo sprint

| Sprint | Màn hình / thành phần ưu tiên |
|---|---|
| S1 | Đăng nhập, danh sách/tạo ca khám, nhập transcript. |
| S2 | `SoapEditor` 4 khối, banner bản nháp, review với mock SOAP JSON. |
| S3 | `MissingChecklist`, nhãn `Chưa ghi nhận`, upload transcript. |
| S4 | `IcdSuggestionList`, approval dialog, read-only note sau ký, version metadata. |
| S5 | Evidence panel (click câu → nguồn), PDF, audit list cho admin. |
| S6 | Diff AI vs bản duyệt, disclaimer ICD, bug bash và polish demo. |
