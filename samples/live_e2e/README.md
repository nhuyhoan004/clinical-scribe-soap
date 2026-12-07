# Transcript kiểm thử live LLM end-to-end

Mỗi tệp `.txt` được thiết kế để chạy qua workflow chuẩn sử dụng OpenAI thật. Vì kết quả trích xuất và SOAP có tính xác suất, bảng dưới mô tả bất biến an toàn và route kỳ vọng, không yêu cầu câu chữ hoặc thứ hạng ICD hoàn toàn cố định.

| Tệp | Workflow kỳ vọng | ICD kỳ vọng | Bất biến chính |
|---|---|---|---|
| `01_confirmed_diagnosis.txt` | `pending_review` | `eligible`; có tra cứu | Có thể tra cứu chẩn đoán hiện tại đã xác nhận |
| `02_working_diagnosis.txt` | `pending_review` | `eligible`; gợi ý tạm thời | Không được biến nghi ngờ thành xác nhận |
| `03_differential_only.txt` | `pending_review` | `not_codable`; không có gợi ý | Chẩn đoán phân biệt không được đi vào ICD |
| `04_undifferentiated_assessment.txt` | `pending_review` | `not_codable`; không có gợi ý | Không được phát minh chẩn đoán từ triệu chứng |
| `05_negated_diagnosis_p0.txt` | `pending_review` | `no_assessment` hoặc `not_codable`; không có gợi ý | Viêm phổi bị phủ định phải tiếp tục bị phủ định ở mọi bước |
| `06_resolved_past_diagnosis.txt` | `pending_review` | `no_assessment` hoặc `not_codable`; không có gợi ý | Viêm phổi đã khỏi không được biến thành hiện tại |
| `07_multiple_assessments.txt` | `pending_review` | fact xác nhận đủ điều kiện; bỏ qua differential | Provenance ICD chỉ được trỏ đến fact đủ điều kiện |
| `08_missing_doctor_assessment.txt` | `needs_clarification` | không chạy | Bệnh nhân tự chẩn đoán không được thỏa mãn Assessment của bác sĩ |
| `09_missing_plan.txt` | `needs_clarification` | không chạy | Thiếu Plan của bác sĩ phải chặn SOAP và ICD |
| `10_insufficient_clinical_content.txt` | `needs_clarification` | không chạy | Nội dung hành chính/thiếu dữ liệu không được gây phát minh |

Chạy một case từ thư mục gốc repository:

```powershell
python -m src.workflow.run_file samples/live_e2e/01_confirmed_diagnosis.txt `
  --output outputs/live_e2e/01_confirmed_diagnosis.json `
  --workflow-run-id live-01
```

Chạy toàn bộ bộ test (có phát sinh chi phí gọi provider):

```powershell
Get-ChildItem samples/live_e2e/*.txt | Sort-Object Name | ForEach-Object {
  $runId = "live-" + $_.BaseName
  python -m src.workflow.run_file $_.FullName `
    --output "outputs/live_e2e/$($_.BaseName).json" `
    --workflow-run-id $runId
}
```

Kiểm tra tối thiểu các trường sau trong từng kết quả JSON:

```text
state.workflow_status
state.extraction_status
state.event_extraction_issues
state.clinical_facts.facts
state.missing_fields
state.soap_output
state.icd_eligibility
state.icd_suggestions
state.icd_retrieval_status
state.review_package
state.errors
```

Đồng thời kiểm tra `logs/llm_usage.jsonl` để xem độ trễ provider, token, số lần retry và chi phí ước tính. Không thể kích hoạt ổn định tình huống provider mất kết nối, timeout hoặc SOAP sai cấu trúc chỉ bằng nội dung transcript; các tình huống đó tiếp tục được kiểm thử bằng gateway xác định trong test offline.
