# Kiến trúc và luồng hoạt động AI Core — Clinical Scribe SOAP

> Cập nhật theo implementation hiện tại ngày 13/08/2026.
>
> Phạm vi tài liệu chỉ bao gồm AI core: transcript, extraction, grounding,
> completeness, Human-in-the-loop (HITL), SOAP, ICD và gói kết quả cho bác sĩ.
> Backend lưu trữ, API nghiệp vụ, phân quyền, ký hồ sơ và frontend không thuộc
> phạm vi implementation của tài liệu này.

## 1. Mục tiêu và nguyên tắc

AI core nhận transcript tiếng Việt của một buổi khám và tạo bản nháp có thể
truy vết:

1. Chuẩn hóa transcript nhưng vẫn giữ ánh xạ về văn bản gốc.
2. Trích xuất các clinical event có evidence.
3. Ground và kiểm tra ngữ nghĩa bằng code.
4. Chỉ hỏi bác sĩ khi thiếu trường bắt buộc hoặc có ambiguity đủ quan trọng.
5. Sinh SOAP từ các fact đã được chấp nhận.
6. Chỉ tra ICD từ Assessment đủ điều kiện của bác sĩ.
7. Trả về `review_package` để bác sĩ rà soát; AI không phê duyệt hoặc ký note.

Ba nguyên tắc xuyên suốt:

- **Evidence-first:** fact từ model phải trỏ được về transcript gốc; fact do
  bác sĩ sửa/duyệt phải có clinician-review evidence và audit key.
- **LLM hẹp, code sở hữu policy:** LLM nhận diện candidate và diễn đạt SOAP;
  code sở hữu source span, semantic guard, completeness, routing, review
  mutation, ICD eligibility và safety.
- **Giảm bottleneck:** warning kỹ thuật/routine không mặc định bắt bác sĩ xử
  lý. Chỉ blocker lâm sàng mới dừng luồng.

## 2. Luồng tổng thể

```mermaid
flowchart TD
    A["Transcript tiếng Việt"] --> B["normalize_transcript"]
    B --> C{"Ngôn ngữ được hỗ trợ?"}
    C -->|Không| X1["END: unsupported_language"]
    C -->|Có| D["extract_clinical_events"]
    D --> E{"Extraction failed?"}
    E -->|Có| X2["END: extraction_failed"]
    E -->|Không| F["detect_missing_fields"]

    F --> G{"Thiếu field blocking?"}
    G -->|Có| H["generate_clarification_questions"]
    H --> I["request_clarification / interrupt"]
    I -->|provide_diagnosis / confirm_undetermined| F
    I -->|provide_information| B
    I -->|Hết số vòng| X3["END: clarification_exhausted"]

    G -->|Không| J{"Có review item blocking?"}
    J -->|Có| K["request_actionable_review / interrupt"]
    K -->|approve / edit / delete| F
    K -->|Hết số vòng| X4["END: actionable_review_exhausted"]

    J -->|Không| L["compose_soap"]
    L --> M{"SOAP thành công?"}
    M -->|Không| X5["END: soap_failed"]
    M -->|Có| N["assess_icd_eligibility"]
    N --> O{"Có Assessment eligible?"}
    O -->|Không| P["finalize_icd_not_run"]
    O -->|Có| Q["retrieve_icd"]
    P --> R["build_review_package"]
    Q --> R
    R --> X6["END: pending_review"]
```

Thứ tự ưu tiên quan trọng:

```text
blocking missing field
  > blocking actionable review
  > SOAP
  > ICD
  > final review package
```

Nếu vừa thiếu Assessment vừa có warning từ extraction cũ, hệ thống hỏi
Assessment trước. Diagnosis do bác sĩ nhập được materialize trực tiếp với
`clinician_review` evidence; chỉ câu trả lời generic cho field khác mới được
thêm vào transcript và chạy extraction lại.

## 3. State và các trạng thái biên

Graph dùng một `ClinicalNoteState`. Kết quả ngoài graph được validate thành
`ClinicalWorkflowResult` trước khi ghi JSON.

Nhóm field chính:

| Nhóm | Field tiêu biểu | Ý nghĩa |
|---|---|---|
| Đầu vào | `workflow_run_id`, `transcript` | ID ổn định và transcript gốc |
| Chuẩn hóa | `normalized_text`, `normalization`, `language_validation` | Speaker turns và offset map |
| Extraction/routing | `clinical_events`, `clinical_facts`, `event_extraction_issues`, `extraction_status` | Clinical Event schema 2.2; extraction chỉ tạo event/turn decision, node routing tạo projection downstream duy nhất |
| Completeness | `missing_fields`, `missing_field_diagnostics`, `actionable_review_items`, các cờ blocking | Quyết định có được sinh SOAP hay chưa |
| HITL | `clarification_history`, `actionable_review_history`, số vòng và review keys | Audit các quyết định của người dùng |
| SOAP | `soap_output` | Bốn section cùng `fact_ids` |
| ICD | `icd_eligibility`, `icd_suggestions`, `icd_retrieval_status`, metadata | Eligibility và retrieval có truy vết |
| Đầu ra | `review_package`, `errors`, `workflow_status` | Boundary cuối cho bác sĩ |

Các trạng thái kết thúc đáng chú ý:

| Trạng thái | Ý nghĩa | UI nên làm gì |
|---|---|---|
| `unsupported_language` | Không xác minh được transcript tiếng Việt | Sửa/thay transcript rồi chạy lại |
| `extraction_failed` | Không có extraction dùng được | Hiện lỗi kỹ thuật, cho retry |
| `clarification_exhausted` | Hết số vòng nhưng vẫn thiếu field bắt buộc | Cho bác sĩ sửa transcript hoặc tạo lại lượt chạy |
| `actionable_review_exhausted` | Hết số vòng nhưng vẫn còn blocker | Dừng an toàn, yêu cầu can thiệp thủ công |
| `soap_failed` | Không thể tạo cả SOAP render và output hợp lệ | Hiện fact/evidence và lỗi; không chạy ICD |
| `pending_review` | AI core hoàn tất | Hiện SOAP, ICD và warning để bác sĩ rà soát |

`needs_clarification` hiện là tên trạng thái nội bộ dùng cho cả việc thiếu field
và blocker review. Consumer không nên phân loại screen chỉ bằng field này; phải
đọc `__interrupt__.value.type`:

- `clarification_required` → screen bổ sung thông tin.
- `actionable_review_required` → screen xác minh fact.

## 4. Cơ chế từng node

### 4.1 `normalize_transcript`

**Đầu vào:** `transcript` gốc.

**Cơ chế deterministic:**

- Chuẩn hóa whitespace và xuống dòng.
- Chuẩn hóa speaker alias: `BS`, `Bác sĩ`, `BN`, `Bệnh nhân`.
- Mở rộng một danh sách viết tắt đã được cấu hình như `HA`, `XN`, `CTM`,
  `CĐPB`.
- Chuẩn hóa một số đơn vị như huyết áp, nhiệt độ và mạch.
- Tách transcript thành các `SpeakerTurn`.
- Tạo `offset_map` để ánh xạ span từ normalized text về raw transcript.
- Kiểm tra ngôn ngữ tiếng Việt trước khi gọi LLM.

Node khởi tạo lại state nghiệp vụ khi generic clarification làm transcript thay
đổi, nhưng bảo toàn lịch sử và số vòng HITL. Structured diagnosis clarification
không đi qua node này.

**Không dùng LLM.**

### 4.2 `extract_clinical_events`

Node dùng `ClinicalEventExtractor` và thực hiện đúng một structured LLM call
trong mỗi lượt extraction.

LLM chỉ trả schema candidate tối giản theo từng turn:

```text
turn_index
events[]:
  evidence_quote
  event_type
  polarity
  temporal_status
  verification_status
  qualifiers[] {kind, quote}
unresolved_quotes[]
```

LLM không được tạo ID, offset, confidence, SOAP, ICD hoặc recommendation mới.
Mỗi clinical claim phải atomic; câu có nhiều claim phải tách thành nhiều event.

Event type hiện hỗ trợ:

- `symptom`, `condition`, `observation`;
- `medication`, `allergy`, `investigation`, `care_action`;
- `history`, `patient_belief`.

Sau structured output, node gọi grounding và chiếu Clinical Event đã accepted thành
`ClinicalFact` cho SOAP/ICD.

### 4.3 Grounding bên trong extraction

Grounding không phải một LangGraph node riêng; nó chạy ngay trong extractor.
Nó không gọi LLM verifier.

Các bước chính:

1. Xác minh `turn_index` tồn tại và mỗi turn chỉ xuất hiện một lần.
2. Tìm `evidence_quote` trong đúng lượt nói:
   - exact match;
   - trim punctuation;
   - case/whitespace-flexible match hữu hạn;
   - nếu không tìm được hoặc có nhiều match, giữ thành `ReviewCandidate` thay
     vì tự suy diễn semantic match.
3. Map evidence về raw transcript và tạo source span.
4. Derive `documentation_context` từ speaker và event semantics.
5. Ground qualifier trong cùng turn, kiểm tra khoảng cách tối đa, type hợp lệ và
   normalize các dạng an toàn.
6. Kiểm tra semantic contract, provenance, assertion và temporality.
7. Sinh ID ổn định và phân loại validation status.

Ba trạng thái event:

| Trạng thái | Ý nghĩa | Có đi downstream không? |
|---|---|---|
| `accepted` | Ground và semantic contract hợp lệ | Có |
| `accepted_with_warning` | Fact dùng được nhưng có warning không chặn | Có |
| `needs_review` | Có conflict cần bác sĩ quyết định | Không, cho đến khi review |

`ClinicalEventsOutput.status`:

- `success`: không có issue/review blocker.
- `degraded`: còn issue, unresolved span, review candidate hoặc event cần review.
- `failed`: provider/structured output hỏng hoặc không tạo được dữ liệu dùng được.

Một số guard quan trọng:

- Condition do bệnh nhân tự suy đoán phải là `patient_belief`, không phải
  clinician Assessment.
- Plan tương lai không được lấy từ lời bệnh nhân.
- Differential phải uncertain; confirmed phải affirmed; refuted phải negated.
- Evidence phủ định không được gắn polarity affirmed.
- Nội dung đã khỏi/quá khứ/kế hoạch không được gắn active.
- Planned medication có qualifier an toàn không ground được sẽ cần review.

### 4.4 `detect_missing_fields`

Đây là Completeness native, hoàn toàn deterministic và chạy trực tiếp trên
Clinical Event. Chỉ `accepted` và `accepted_with_warning` được tính là có dữ liệu.

Template ngoại trú tổng quát hiện yêu cầu:

| Field | Mức | Điều kiện chính |
|---|---|---|
| `chief_complaint` | Blocking | Symptom hiện tại, affirmed/uncertain |
| `assessment` | Blocking | Condition hiện tại từ `clinician_assessment`, loại confirmed/working; hoặc undifferentiated đã được bác sĩ xác nhận qua clarification |
| `plan` | Blocking | Medication/investigation/care action planned từ `clinician_plan` |
| `allergy` | Warning | Allergy hiện tại/unknown |
| `medication` | Warning | Medication đang dùng/unknown |

Node đồng thời chuyển grounding output thành `actionable_review_items` tối thiểu.
Các issue kỹ thuật như normalized quote recovery không mặc định tạo việc cho
bác sĩ.

Criticality hiện tại:

- `condition`, `allergy`, planned `medication`: `review_sensitive` → blocker.
- Các event khác và unresolved routine: warning, không chặn SOAP.

Output chính:

```text
missing_fields
missing_field_diagnostics
actionable_review_items
has_blocking_missing_fields
has_blocking_review_items
ready_for_generation
```

### 4.5 `generate_clarification_questions`

Node không dùng LLM để viết câu hỏi. Nó lấy `question_hint` cố định từ template
cho các missing field blocking.

Ba câu hỏi mặc định theo template hiện tại:

1. `chief_complaint`: “Lý do khám hoặc triệu chứng chính hiện tại là gì?”
2. `assessment`: “Chẩn đoán xác định hoặc chẩn đoán làm việc hiện tại của bác sĩ là gì?”
3. `plan`: “Kế hoạch xử trí, điều trị, xét nghiệm hoặc theo dõi hiện tại là gì?”

Mỗi câu hỏi có `missing_reason`:

- `not_mentioned`;
- `candidate_rejected`;
- `source_mismatch`;
- `insufficient_semantics`.

### 4.6 `request_clarification`

Node tạo `clarification_required` rồi gọi LangGraph `interrupt`. Human response:

```json
{
  "answers": [
    {
      "field": "assessment",
      "speaker": "doctor",
      "action": "provide_diagnosis",
      "text": "Viêm phế quản cấp"
    }
  ]
}
```

Nếu chưa thể chốt chẩn đoán:

```json
{
  "answers": [
    {
      "field": "assessment",
      "speaker": "doctor",
      "action": "confirm_undetermined"
    }
  ]
}
```

Ràng buộc:

- Không được trả field không được hỏi.
- `action` phải nằm trong `question.allowed_actions`.
- Field yêu cầu nguồn bác sĩ phải có `speaker=doctor`.
- `provide_diagnosis` cần `text`; `confirm_undetermined` không nhận `text`.
- `text` generic chỉ là một turn, không chứa prefix `BS:`/`BN:`.
- Mặc định tối đa hai vòng.

`provide_diagnosis` tạo trực tiếp working-diagnosis event. `confirm_undetermined`
tạo undifferentiated event đã được bác sĩ attestation. Cả hai có
`clinician_review` evidence, không sửa transcript và không gọi extractor.

`provide_information` cho chief complaint/plan vẫn được thêm prefix speaker vào
transcript rồi route về normalize và extractor. Nếu một response chứa cả
diagnosis action và generic answer, chỉ generic answer đi qua extraction;
diagnosis được materialize lại deterministic từ `clarification_history`.

### 4.7 `request_actionable_review`

Node chỉ interrupt khi có ít nhất một review item `blocking`. Request có quote,
reason, criticality, related field và `allowed_actions`.

Ba action:

| Action | Tác động | Gọi LLM/re-extract? |
|---|---|---|
| `approve` | Chấp nhận semantics hiện có, thêm clinician attestation | Không |
| `edit` | Thay bằng Clinical Event có cấu trúc do bác sĩ nhập | Không |
| `delete` | Bỏ event/candidate/span khỏi canonical output | Không |

`approve` chỉ xuất hiện khi semantic source đủ an toàn. Planned medication thiếu
liều/tần suất hoặc semantic conflict không an toàn chỉ được `edit`/`delete`.

Sau action, code cập nhật events, issues, review keys và audit history, sau đó
chạy lại completeness. Transcript không đổi và extractor không chạy lại.

### 4.8 `compose_soap`

Node chỉ chạy khi không còn missing field hoặc review item blocking.

SOAP được sinh bằng hybrid composer với ranh giới an toàn do code sở hữu:

1. Code gửi skeleton đủ S/O/A/P và few-shot bốn phần cho LLM; LLM không nhận raw
   transcript hay ICD.
2. LLM diễn đạt từng group rồi trả `text + fact_ids`. Code kiểm tra coverage,
   section, grouping, số liệu, modifier, assessment type và từ nội dung có nguồn.
3. Fact có review warning, phủ định/không chắc chắn/quá khứ hoặc `surface_locked`
   không được gửi cho renderer; code chèn lại nguyên nghĩa vào đúng section.
4. Assessment chỉ được diễn đạt accepted clinician Assessment fact. Plan chỉ nhận
   clinician-plan fact có `temporality=planned`; không được thêm chẩn đoán, thuốc,
   liều, tư vấn, xét nghiệm hoặc tái khám mới.
5. Provider/output/guard lỗi dùng `deterministic_fallback`, không repair call; bản
   fallback dựng cả bốn phần trực tiếp từ facts đã được chấp nhận.

`generation_mode=llm_rendered` nghĩa các fact đủ điều kiện trong cả S/O/A/P đã qua
LLM renderer; fact nhạy cảm có thể vẫn code-owned. Hai mode còn lại là
`deterministic` và `deterministic_fallback`.

### 4.9 `assess_icd_eligibility`

Node deterministic, chạy trên accepted Assessment fact và provenance—not SOAP
text.

Eligible:

- `confirmed_diagnosis` hiện tại, affirmed;
- `working_diagnosis` hiện tại, present/uncertain; suggestion phải provisional.

Không eligible:

- differential hoặc undifferentiated assessment;
- phủ định/unknown;
- past/resolved;
- không có Assessment từ bác sĩ.

### 4.10 `finalize_icd_not_run`

Nếu không có Assessment eligible, hệ thống chủ động đặt ICD `not_run`, suggestions
rỗng và vẫn tiếp tục tạo review package. Không có ICD không đồng nghĩa workflow
thất bại.

### 4.11 `retrieve_icd`

Mặc định dùng Stage 5 Hybrid Rerank cho từng Assessment eligible:

```text
Assessment fact
  → deterministic query/context
  → lexical Top K || OpenRouter BGE-M3 dense Top K
  → Reciprocal Rank Fusion
  → structured rerank
  → abstention + catalog safety
  → tối đa 5 suggestion
```

LLM query fallback chỉ được cân nhắc khi retrieval abstain vì thiếu specificity,
có grounded context bổ sung và config cho phép. Retrieval không sinh diagnosis.

Các trạng thái:

- `matched`: có suggestion.
- `abstained`: không có match đủ an toàn.
- `degraded`: dense unavailable, dùng fallback lexical có metadata.
- `failed`: lỗi kỹ thuật; suggestions rỗng nhưng workflow vẫn review được.
- `not_run`: không có Assessment đủ điều kiện.

Mỗi suggestion có `assessment_fact_id`, rank, retrieval score, warning,
provisional và safety flags.

### 4.12 `build_review_package`

Node cuối không gọi LLM và không phê duyệt. Nó gom:

- accepted fact IDs;
- extraction status/issues;
- warning field không blocking;
- SOAP output;
- ICD eligibility, suggestions và metadata;
- warning cuối cho bác sĩ.

Kết quả luôn có `status=pending_review`. Việc bác sĩ chấp nhận ICD, sửa note,
lưu/ký là trách nhiệm của hệ thống bên ngoài AI core.

## 5. Số lần gọi model trong các nhánh phổ biến

| Nhánh | Extraction LLM | SOAP LLM | Embedding online |
|---|---:|---:|---:|
| Happy path, ICD eligible | 1 | 1 | Thường 1 query/Assessment |
| Diagnosis clarification native | 1 | 1 | Sau khi pass eligibility |
| Generic clarification một vòng | 2 | 1 | Sau khi pass eligibility |
| Xác nhận chưa xác định | 1 | 1 | 0 |
| Review-only approve/edit/delete | 1 | 1 | Sau review nếu eligible |
| ICD not eligible | 1 | 1 | 0 |
| Extraction failed | Theo retry config | 0 | 0 |
| SOAP render lỗi | 1 | 1 rồi deterministic fallback | Tùy eligibility |

Actionable review và diagnosis clarification không làm tăng số extraction call.
Chỉ generic clarification làm re-extraction vì transcript thực sự thay đổi.

## 6. Các screen AI core cần thiết cho MVP

Phần này mô tả contract màn hình, không yêu cầu AI core implement frontend.
Không cần tạo một screen riêng cho từng LangGraph node.

### Screen 1 — Transcript và trạng thái xử lý

**Mục đích:** nhận transcript, bắt đầu workflow và cho thấy tiến trình ở mức dễ
hiểu.

Nội dung tối thiểu:

- Transcript gốc, phân biệt lượt bác sĩ/bệnh nhân.
- CTA “Phân tích và tạo bản nháp”.
- Loading state theo nhóm: chuẩn hóa → trích xuất → kiểm tra đầy đủ.
- Lỗi input/ngôn ngữ/extraction không chứa raw PHI trong toast.

Không cần hiển thị prompt, token nội bộ hoặc mọi node kỹ thuật cho bác sĩ.

### Screen 2 — Bổ sung thông tin bắt buộc

Kích hoạt khi interrupt type là `clarification_required`.

Hiển thị:

- `questions[].question`;
- lý do thiếu dưới dạng trợ giúp, không phải lỗi của bác sĩ;
- evidence/related issue nếu có;
- vòng hiện tại trên số vòng tối đa.

Input:

- Một ô trả lời cho mỗi `field`.
- Với `required_source=doctor`, UI khóa speaker là bác sĩ.
- Với Assessment, render đúng hai lựa chọn từ `allowed_actions`: nhập diagnosis
  hoặc xác nhận “Chưa xác định chẩn đoán”.
- Submit toàn bộ blocking questions trong `answers[]`.

Chỉ hiển thị “Đang phân tích lại thông tin vừa bổ sung” nếu response có
`provide_information`. Diagnosis action native chỉ cần trạng thái cập nhật ngắn;
không tuyên bố đang gọi lại AI extractor.

### Screen 3 — Xác minh fact cần hành động

Kích hoạt khi interrupt type là `actionable_review_required`.

Mỗi card cần:

- quote và vị trí/source turn;
- message/reason dễ hiểu;
- badge blocking hoặc warning;
- chỉ render action có trong `allowed_actions`.

Hành động:

- **Chấp nhận:** gửi `approve`.
- **Sửa:** form có cấu trúc tương ứng `StructuredEventReplacement`; UI có thể
  dùng field thân thiện nhưng payload phải đúng enum/schema.
- **Xóa:** gửi `delete`, nên có xác nhận ngắn.

Tất cả blocker phải có decision trước khi submit. Sau submit không cần trạng thái
“AI đang trích xuất lại”; chỉ cần “Đang áp dụng quyết định và kiểm tra đầy đủ”.

### Screen 4 — Review SOAP và ICD

Kích hoạt khi `workflow_status=pending_review`.

Layout desktop khuyến nghị ba vùng:

1. SOAP S/O/A/P.
2. Warning và ICD tham khảo.
3. Transcript/evidence.

Yêu cầu:

- Luôn gắn nhãn “Bản nháp — cần bác sĩ rà soát”.
- Mỗi SOAP item có thể mở các `fact_ids`, rồi highlight evidence span tương ứng.
- Hiện `generation_mode`/fallback warning bằng ngôn ngữ thân thiện.
- Warning routine không chặn đọc SOAP, nhưng vẫn có thể xem và xử lý ngoài AI
  core nếu sản phẩm muốn.
- ICD luôn là tham khảo; hiển thị code, title, provisional, warnings/safety flag
  và Assessment nguồn.
- `not_run`, `abstained`, `degraded`, `failed` phải có empty/error state khác
  nhau, không dùng chung “không có ICD”.

AI core chỉ cung cấp `review_package`; action sửa SOAP, chọn ICD và ký note thuộc
backend/frontend và phải được audit riêng.

### Screen 5 — Dừng an toàn / lỗi có thể phục hồi

Có thể là state của Screen 1 thay vì route riêng. Cần phân biệt:

- transcript không hỗ trợ;
- extraction/provider lỗi;
- clarification/review hết vòng;
- SOAP lỗi;
- ICD lỗi nhưng SOAP vẫn review được.

CTA phù hợp là sửa transcript, retry workflow hoặc tiếp tục review SOAP không có
ICD. Không được tự động chuyển một lỗi AI thành nội dung lâm sàng.

### Mapping state sang screen

| Điều kiện | Screen |
|---|---|
| Đang chạy, chưa interrupt | Transcript + loading |
| `__interrupt__.value.type=clarification_required` | Bổ sung thông tin |
| `__interrupt__.value.type=actionable_review_required` | Xác minh fact |
| `workflow_status=pending_review` | Review SOAP và ICD |
| Terminal error status | Dừng an toàn/lỗi |

## 7. Invariant tích hợp UI/consumer

- Luôn gửi lại đúng `workflow_run_id/thread_id` khi resume HITL.
- Không tự sửa transcript bằng dữ liệu warning; chỉ clarification answer mới được
  append vào transcript.
- Không gửi `approve` nếu action không có trong `allowed_actions`.
- Không coi warning routine là blocker nếu AI core không đánh dấu blocking.
- Không dùng SOAP prose làm query ICD hoặc nguồn evidence; dùng fact ID.
- Không tự coi `pending_review` là approved/signed.
- Không bỏ qua disclaimer và provenance khi trình bày kết quả.

## 8. Bản đồ implementation

| Thành phần | File |
|---|---|
| Graph topology/routing | `src/workflow/graph.py` |
| State/result contract | `src/workflow/state.py` |
| Normalize/language | `src/transcript/`, `src/workflow/nodes/normalize.py` |
| Extractor candidate | `src/extraction/extractor.py` |
| Grounding | `src/extraction/grounding.py` |
| Event schema | `src/extraction/event_models.py` |
| Downstream projection | `src/extraction/downstream_projection.py` |
| Completeness/review selection | `src/completeness/` |
| HITL nodes | `src/workflow/nodes/clarification.py`, `actionable_review.py` |
| SOAP | `src/soap/`, `templates/soap/*.json`, `templates/soap/fewshots/*.json` |
| ICD | `src/icd/`, `config/icd_retrieval.yaml` |
| Final review package | `src/workflow/nodes/review.py`, `src/workflow/review.py` |
| CLI runners | `src/workflow/run_file.py`, `src/workflow/run_hitl.py` |

## 9. Hạn chế hiện tại cần biết

- Chỉ có một completeness/SOAP template ngoại trú tổng quát, chưa chia chuyên
  khoa.
- Semantic support của câu SOAP chưa có verifier riêng; hiện dựa trên skeleton,
  fact IDs, numeric guard, prompt và mandatory clinician review.
- Một điều kiện trong Plan có thể được extractor giữ thành unresolved routine và
  không xuất hiện trọn vẹn trong SOAP; cần đo trên evaluation set trước khi thêm
  guard mới.
- Rerank ICD có thể xếp exact diagnosis dưới một mã gần nghĩa; `matched` chỉ là
  trạng thái retrieval, không phải xác nhận mã đúng.
- `needs_clarification` đang dùng chung cho hai loại HITL; consumer phải dựa vào
  interrupt payload type.
- In-memory HITL checkpointer phù hợp CLI/MVP test, không thay thế durable
  checkpointer của backend production.
- Whitelist serializer hiện cần được theo dõi khi thêm model state mới, đặc biệt
  nếu sản phẩm cần reload/audit checkpoint sau khi workflow đã hoàn tất.
- `review_package` cuối hiện mang extraction issues và review candidates nhưng
  chưa mang nguyên vẹn `actionable_review_items` warning-only cùng
  `allowed_actions`. Consumer muốn cho bác sĩ xử lý warning routine tại màn cuối
  phải giữ canonical workflow state hoặc mở rộng presentation contract; không
  được tự dựng action từ message tự do.

Hướng dẫn chạy và tiêu chí kiểm thử nằm tại
[`SELF_TEST_GUIDE.md`](SELF_TEST_GUIDE.md).
