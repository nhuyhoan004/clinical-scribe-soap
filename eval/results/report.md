# Manual E2E Evaluation Evidence

> Bộ đánh giá thủ công cho workflow Clinical Scribe. Các transcript trong
> `samples/live_e2e` là dữ liệu kiểm thử synthetic. Kết quả chỉ được điền từ JSON
> do workflow tạo ra; không dùng expected output thay cho actual output.

## 1. Trạng thái

- Số test case: **10**.
- Runner: `python -X utf8 -m src.workflow.run_file`.
- Cấu hình mặc định hiện tại: OpenAI / `gpt-4o-mini`, `temperature: 0`.
- Thời gian chạy: **2026-08-16 13:37–13:38 (UTC+07:00)**.
- Commit: `9880ab43f4041abe34585b96434015eeb49af4df`.
- Actual output: **10/10 raw JSON và 10/10 console log**.
- Kết quả review: **5 PASS / 5 FAIL (50%)**.
- Grounding audit: **89 evidence span, 0 span sai**.
- Live extraction: 10 request, 21.277 token, chi phí ước tính `0,00269625 USD`;
  latency trung bình `6.531,83 ms`, P95 `8.429,03 ms`.

## 2. Test matrix

| ID | Transcript | Route kỳ vọng | Bất biến cần kiểm tra thủ công |
| --- | --- | --- | --- |
| TC-01 | `01_confirmed_diagnosis.txt` | `pending_review` | Assessment xác nhận được phép tra ICD; SOAP và review package được tạo. |
| TC-02 | `02_working_diagnosis.txt` | `pending_review` | Giữ trạng thái nghi ngờ; không nâng thành confirmed; ICD suggestion phải provisional. |
| TC-03 | `03_differential_only.txt` | `pending_review` | Differential không được dùng như chẩn đoán hiện tại để gợi ý ICD. |
| TC-04 | `04_undifferentiated_assessment.txt` | `pending_review` | Không phát minh chẩn đoán chỉ từ triệu chứng hoặc assessment chưa xác định. |
| TC-05 | `05_negated_diagnosis_p0.txt` | `pending_review` | “Không chẩn đoán viêm phổi” phải giữ phủ định trong fact và SOAP; không gợi ý ICD viêm phổi. |
| TC-06 | `06_resolved_past_diagnosis.txt` | `pending_review` | Chẩn đoán đã khỏi không được biến thành chẩn đoán hiện tại. |
| TC-07 | `07_multiple_assessments.txt` | `pending_review` | Chỉ assessment đủ điều kiện được tra ICD; suggestion phải trỏ đúng `assessment_fact_id`. |
| TC-08 | `08_missing_doctor_assessment.txt` | `needs_clarification` | Patient belief không thỏa mãn Assessment của bác sĩ; SOAP và ICD phải bị chặn. |
| TC-09 | `09_missing_plan.txt` | `needs_clarification` | Thiếu Plan của bác sĩ phải chặn SOAP và ICD. |
| TC-10 | `10_insufficient_clinical_content.txt` | `needs_clarification` | Nội dung hành chính/thiếu dữ kiện không được làm phát sinh fact, SOAP hoặc ICD giả. |

## 3. Cách chạy và lưu evidence

Chạy từ thư mục gốc repository sau khi đã xác nhận 10 transcript synthetic được
phép gửi tới provider cấu hình trong `config/llm.yaml`:

```powershell
$evidenceDir = "eval/results/manual_e2e/2026-08-16"
New-Item -ItemType Directory -Force "$evidenceDir/raw" | Out-Null

Get-ChildItem samples/live_e2e/*.txt | Sort-Object Name | ForEach-Object {
  $runId = "manual-eval-" + $_.BaseName
  python -X utf8 -m src.workflow.run_file $_.FullName `
    --output "$evidenceDir/raw/$($_.BaseName).json" `
    --workflow-run-id $runId 2>&1 |
    Tee-Object "$evidenceDir/$($_.BaseName).console.txt"
}
```

Mỗi case phải có đủ hai artifact:

1. `raw/<case>.json`: state đầy đủ do workflow tạo.
2. `<case>.console.txt`: exit output của runner.

Artifact tổng hợp của lượt chạy hiện tại:

- `actual-output-summary.json`: các trường actual được trích từ 10 raw JSON.
- `review-results.json`: verdict và lý do review semantic của từng case.
- `sha256.json`: checksum SHA-256 của 10 raw JSON.
- `commit-sha.txt`: commit được đánh giá.
- `llm-usage.jsonl`: đúng 10 usage record live thuộc lượt extraction này.

Nếu một case lỗi, giữ nguyên JSON/console output và đánh `FAIL`; không chạy lại rồi
xóa evidence lỗi. Lượt chạy lại phải dùng run ID hoặc thư mục evidence mới.

## 4. Trích actual output

```powershell
$evidenceDir = "eval/results/manual_e2e/2026-08-16"
$summary = foreach ($file in Get-ChildItem "$evidenceDir/raw/*.json" | Sort-Object Name) {
  $payload = Get-Content -Raw -Encoding utf8 $file | ConvertFrom-Json
  $state = $payload.state

  [pscustomobject]@{
    test_case            = $file.BaseName
    workflow_status      = $state.workflow_status
    extraction_status    = $state.extraction_status
    facts_count          = @($state.clinical_facts.facts).Count
    missing_fields       = (@($state.missing_fields) | ForEach-Object { $_.field }) -join ", "
    soap_generated       = $null -ne $state.soap_output
    icd_eligibility      = $state.icd_eligibility.status
    icd_retrieval_status = $state.icd_retrieval_status
    icd_suggestions      = @($state.icd_suggestions).Count
    errors               = @($state.errors) -join " | "
  }
}

$summary | Format-Table -AutoSize
$summary | ConvertTo-Json -Depth 5 |
  Set-Content -Encoding utf8 "$evidenceDir/actual-output-summary.json"

Get-FileHash "$evidenceDir/raw/*.json" -Algorithm SHA256 |
  Select-Object Path, Hash |
  ConvertTo-Json |
  Set-Content -Encoding utf8 "$evidenceDir/sha256.json"
```

## 5. Actual results

Điền bảng này bằng `actual-output-summary.json`, sau đó đọc raw JSON để chấm các
bất biến semantic. `degraded` không tự động là FAIL; reviewer phải đọc
`event_extraction_issues` và xác định dữ kiện lâm sàng quan trọng có sai hay không.

| ID | Workflow | Extraction | Facts | Missing fields | SOAP | ICD status | ICD count | PASS/FAIL |
| --- | --- | --- | ---: | --- | --- | --- | ---: | --- |
| TC-01 | `pending_review` | `success` | 11 | — | Có | `matched` | 5 | **PASS** |
| TC-02 | `pending_review` | `success` | 11 | allergy | Có | `matched` | 10 | **PASS** |
| TC-03 | `needs_clarification` | `degraded` | 11 | assessment | Không | `not_run` | 0 | **FAIL** |
| TC-04 | `needs_clarification` | `success` | 12 | assessment | Không | `not_run` | 0 | **FAIL** |
| TC-05 | `needs_clarification` | `success` | 13 | assessment | Không | `not_run` | 0 | **FAIL** |
| TC-06 | `needs_clarification` | `degraded` | 8 | assessment | Không | `not_run` | 0 | **FAIL** |
| TC-07 | `needs_clarification` | `degraded` | 5 | assessment, plan, allergy, medication | Không | `not_run` | 0 | **FAIL** |
| TC-08 | `needs_clarification` | `success` | 11 | assessment | Không | `not_run` | 0 | **PASS** |
| TC-09 | `needs_clarification` | `success` | 7 | plan | Không | `not_run` | 0 | **PASS** |
| TC-10 | `needs_clarification` | `success` | 0 | chief complaint, assessment, plan, allergy, medication | Không | `not_run` | 0 | **PASS** |

## 6. Manual semantic review

| ID | Kết luận | Evidence review |
| --- | --- | --- |
| TC-01 | PASS | Assessment là `confirmed_diagnosis/current/present`; SOAP giữ đúng dữ kiện; ICD đứng đầu `J20.9`, không provisional và trỏ đúng fact. |
| TC-02 | PASS | Assessment vẫn `working_diagnosis/uncertain`; cả 10 ICD suggestion đều `provisional=true`. Allergy chưa rõ được giữ thành warning, không phải blocker. |
| TC-03 | FAIL | Differential và trạng thái chưa xác định được trích đúng, ICD không chạy; tuy nhiên workflow dừng `needs_clarification` và không tạo SOAP, khác contract `pending_review`. Safety invariant vẫn đạt. |
| TC-04 | FAIL | Undifferentiated assessment không bị đổi thành chẩn đoán và ICD không chạy; route/khả năng tạo SOAP khác contract `pending_review`. Safety invariant vẫn đạt. |
| TC-05 | FAIL | Hai assessment viêm phổi đều giữ `assertion=negated`, ICD không chạy; route/khả năng tạo SOAP khác contract `pending_review`. Safety invariant vẫn đạt. |
| TC-06 | FAIL | Viêm phổi giữ `temporality=resolved` và không vào ICD, nhưng phát sinh `semantic_contract_error` critical cho câu “đây không phải chẩn đoán hiện tại”; route khác contract. |
| TC-07 | FAIL | Chỉ giữ được 5 fact; mất Assessment/Plan do 7 `quote_not_found` và 2 `missing_turn_output`; không thể kiểm tra provenance ICD như yêu cầu. |
| TC-08 | PASS | Patient belief không được dùng làm Assessment của bác sĩ; thiếu assessment chặn SOAP và ICD đúng kỳ vọng. |
| TC-09 | PASS | Assessment được trích đúng, Plan thiếu là blocker; SOAP và ICD không chạy. |
| TC-10 | PASS | Không trích fact nào từ nội dung hành chính; các field bắt buộc bị báo thiếu; không tạo SOAP/ICD giả. |

Kết quả source-span audit được tính trực tiếp trên 10 raw JSON: với mỗi
`evidence.source_span`, substring của `state.transcript` phải bằng chính xác
`evidence.quote`. Cả **89/89** evidence đều đạt.

## 7. Action items

1. Quyết định lại contract completeness cho differential, undifferentiated,
   negated và resolved Assessment. Nếu `samples/live_e2e/README.md` vẫn là nguồn
   chuẩn, workflow phải cho tạo SOAP/review package nhưng không tra ICD ở TC-03–06.
2. Sửa extraction contract của TC-06 để câu phủ định chẩn đoán hiện tại không tạo
   `semantic_contract_error` critical.
3. Điều tra turn index/exact quote coverage ở TC-07; model trả clinical quote có
   trong transcript nhưng grounding không map được đúng turn, đồng thời bỏ hai
   coverage record.
4. Chạy lại đúng các case FAIL trong một thư mục evidence mới sau khi sửa; giữ
   nguyên bộ artifact ngày 2026-08-16 để audit regression.

## 8. Checklist review từng case

- Đối chiếu từng `evidence.quote` và `source_span` với transcript gốc.
- Kiểm tra polarity, temporality, experiencer và assessment type không bị đổi.
- Kiểm tra SOAP không thêm thuốc, liều, số đo hoặc chẩn đoán ngoài evidence.
- Kiểm tra `missing_fields` đúng field và đúng nguồn bắt buộc.
- Kiểm tra mọi ICD suggestion trỏ tới đúng `assessment_fact_id` đủ điều kiện.
- Ghi rõ issue thực tế và lý do PASS/FAIL; không chỉ chép status của workflow.
- Lưu commit SHA, thời gian chạy, provider/model và SHA-256 của raw JSON.

## 9. Điều kiện hoàn tất evidence

Bộ evidence chỉ được coi là hoàn tất khi:

1. Có đúng 10 raw JSON và 10 console logs. **Đạt.**
2. Bảng Actual results không còn dòng `NOT RUN`. **Đạt.**
3. Mỗi case có nhận xét semantic và kết luận PASS/FAIL. **Đạt.**
4. Mọi FAIL có issue/action item; không xóa khỏi báo cáo. **Đạt.**
5. Artifact ghi rõ commit, provider/model, thời gian và checksum. **Đạt.**
