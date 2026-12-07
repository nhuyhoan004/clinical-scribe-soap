# Hướng dẫn kiểm thử AI Core — Clinical Scribe SOAP

> Các lệnh trong tài liệu chạy từ thư mục gốc `clinical-scribe-soap` trên PowerShell.
>
> Phân biệt rõ hai loại test: **offline deterministic** không gọi provider và
> **live E2E** có dùng Gemini/OpenRouter, phát sinh quota/chi phí và có tính xác
> suất.

## 1. Mục tiêu kiểm thử

Một lượt test AI core không chỉ kiểm tra “có output”. Cần chứng minh:

- Transcript được tách speaker và giữ đúng raw-source offset.
- Event/fact không bị đổi phủ định, thời điểm, provenance hoặc mức chắc chắn.
- Missing field chặn đúng và câu hỏi đúng field.
- Generic clarification re-extract đúng một lần sau khi thêm transcript mới.
- Diagnosis clarification materialize clinician fact mà không gọi lại extractor.
- Approve/edit/delete không re-extract và không gọi LLM.
- SOAP dùng đủ fact, đúng section, không đổi số liệu.
- ICD chỉ chạy từ Assessment eligible của bác sĩ.
- Lỗi/degraded/abstained có metadata rõ và không phát minh output.
- Kết quả thành công của AI là `pending_review`, không phải approved/signed.

## 2. Chuẩn bị môi trường

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Tạo `.env` cục bộ từ `.env.example`, không commit API key:

```powershell
Copy-Item .env.example .env
```

Live config hiện tại nằm tại:

```text
config/llm.yaml
config/icd_retrieval.yaml
```

Mặc định hiện dùng:

- LLM mặc định: OpenAI-compatible `gpt-4o-mini`; endpoint lấy từ `OPENAI_BASE_URL`.
- Dense ICD: OpenRouter `baai/bge-m3`.

Các secret cần cho full live run:

```dotenv
OPENAI_BASE_URL=https://api.openai.com/v1  # hoặc endpoint OpenAI-compatible của team
OPENAI_API_KEY=...
OPENROUTER_API_KEY=...
```

`GEMINI_API_KEY` chỉ cần khi chủ động chạy smoke script Gemini ở mục 9.

Không in `.env` hoặc key ra terminal/log. Kiểm tra config không lộ secret:

```powershell
Get-Content config\llm.yaml
Get-Content config\icd_retrieval.yaml
```

Nếu terminal Windows gặp lỗi Unicode, dùng:

```powershell
$env:PYTHONIOENCODING = "utf-8"
python -X utf8 ...
```

Không pipe câu trả lời tiếng Việt qua một shell encoding không xác định; mojibake
sẽ làm grounding báo `quote_not_found` dù workflow không có lỗi.

## 3. Test offline theo lớp

Offline tests dùng fake gateway, temporary catalog hoặc dense stub; không gọi
Gemini/OpenRouter.

Nếu `.pytest_cache` hoặc temp mặc định không ghi được:

```powershell
$base = ".tmp-pytest"
```

Chạy theo module:

```powershell
python -m pytest --confcutdir=tests/test_transcript --basetemp="$base/transcript" -p no:cacheprovider tests/test_transcript -q
python -m pytest --confcutdir=tests/test_extraction --basetemp="$base/extraction" -p no:cacheprovider tests/test_extraction -q
python -m pytest --confcutdir=tests/test_completeness --basetemp="$base/completeness" -p no:cacheprovider tests/test_completeness -q
python -m pytest --confcutdir=tests/test_soap --basetemp="$base/soap" -p no:cacheprovider tests/test_soap -q
python -m pytest --confcutdir=tests/test_icd --basetemp="$base/icd" -p no:cacheprovider tests/test_icd -q
python -m pytest --confcutdir=tests/test_workflow --basetemp="$base/workflow" -p no:cacheprovider tests/test_workflow -q
python -m pytest --confcutdir=tests/test_llm --basetemp="$base/llm" -p no:cacheprovider tests/test_llm -q
```

Chạy toàn bộ AI core:

```powershell
python -m pytest `
  --confcutdir=tests/test_workflow `
  --basetemp="$base/ai-core" `
  -p no:cacheprovider `
  tests/test_transcript `
  tests/test_extraction `
  tests/test_completeness `
  tests/test_llm `
  tests/test_soap `
  tests/test_icd `
  tests/test_workflow `
  -q
```

Không đóng đinh số lượng test trong tài liệu; số test sẽ tăng theo code. Tiêu chí
pass là exit code 0, không failed/error và không có network call ngoài ý muốn.

Chạy toàn repository khi cần kiểm tra tích hợp backend:

```powershell
python -m pytest -q
```

Nếu collection dừng tại `tests/conftest.py` vì thiếu `email-validator`, nghĩa là
dependencies chưa được cài đủ theo `requirements.txt`; đây chưa phải lỗi AI
core. Có thể chạy riêng AI core bằng `--confcutdir` như trên để chẩn đoán.

## 4. Bộ test HITL trọng tâm

```powershell
python -m pytest `
  --confcutdir=tests/test_workflow `
  --basetemp="$base/hitl" `
  -p no:cacheprovider `
  tests/test_workflow/test_clarification_hitl.py `
  tests/test_workflow/test_actionable_review_hitl.py `
  -q
```

Các invariant phải được bao phủ:

| Scenario | Kỳ vọng |
|---|---|
| Missing field | Interrupt `clarification_required`; chưa SOAP/ICD |
| Missing + warning | Hỏi missing field trước; warning cũ chưa được review |
| Resume generic clarification | Append đúng `BS:`/`BN:` rồi normalize và extract lại |
| Nhập diagnosis | Tạo working diagnosis với `clinician_review`; không re-extract |
| Xác nhận chưa xác định | Tạo attested undifferentiated Assessment; SOAP chạy, ICD `not_run` |
| Review approve | Có clinician attestation; không gọi extractor |
| Review edit | Replacement đúng schema; không gọi extractor |
| Review delete | Source bị loại; completeness chạy lại; không gọi extractor |
| Hết vòng clarification | `clarification_exhausted` |
| Hết vòng review | `actionable_review_exhausted` |

Để chứng minh review-only không re-extract, kiểm tra mock gateway call count hoặc
node path. Path đúng:

```text
extract → completeness → actionable_review
→ completeness → SOAP → ICD
```

Path sai:

```text
actionable_review → normalize → extract
```

## 5. Kiểm thử từng lớp và tiêu chí pass

### 5.1 Transcript normalization

Chạy:

```powershell
python -m pytest --confcutdir=tests/test_transcript -p no:cacheprovider tests/test_transcript -q
```

Kiểm tra:

- `BS/BN` và alias được nhận đúng speaker.
- Viết tắt/unit chỉ normalize theo config.
- `map_span_to_original` trả đúng đoạn raw text.
- English/mixed/unknown bị chặn trước LLM.

### 5.2 Extraction và grounding

Chạy:

```powershell
python -m pytest --confcutdir=tests/test_extraction -p no:cacheprovider tests/test_extraction -q
```

Kiểm tra cho mỗi accepted event:

```python
event = result.events[0]
evidence = event.evidence[0]
assert transcript[evidence.mention_span.start:evidence.mention_span.end] == evidence.mention_quote
```

Các ca bắt buộc:

- phủ định: “không khó thở” không thành khó thở affirmed;
- thời gian: “đã khỏi” không thành active;
- patient belief không thành clinician Assessment;
- planned investigation/plan không lấy từ bệnh nhân;
- quote trùng lặp thành review candidate thay vì chọn tùy ý;
- qualifier không hợp lệ chỉ làm warning khi an toàn;
- planned medication thiếu safety qualifier phải cần review.

### 5.3 Completeness

Chạy:

```powershell
python -m pytest --confcutdir=tests/test_completeness -p no:cacheprovider tests/test_completeness -q
```

Kiểm tra:

- Chief complaint, Assessment, Plan là blocking.
- Allergy và current medication là warning.
- `needs_review` không được thỏa mãn field.
- `accepted_with_warning` vẫn có thể thỏa mãn field.
- `ready_for_generation` chỉ true khi không có blocker.
- Chỉ conflict/actionable thực sự mới tạo clinician work.

### 5.4 SOAP

Chạy:

```powershell
python -m pytest --confcutdir=tests/test_soap -p no:cacheprovider tests/test_soap -q
```

Kiểm tra:

- Mỗi fact ID xuất hiện đúng một lần.
- Fact nằm đúng S/O/A/P.
- Provider schema và prompt chứa đủ S/O/A/P nhưng không chứa raw transcript hoặc ICD.
- Assessment chỉ diễn đạt fact bác sĩ đã nêu và giữ đúng `assessment_type`/`fact_ids`.
- Plan chỉ diễn đạt fact bác sĩ có `temporality=planned` và giữ đúng `fact_ids`.
- Fact modifier-sensitive được code khóa nguyên nghĩa và không gửi cho renderer.
- Phủ định, temporality, assessment type không đổi.
- Không thay đổi hoặc tạo numeric value.
- Chẩn đoán/chỉ định hoặc token lâm sàng mới không có trong cited fact → `deterministic_fallback`.
- Provider/structured output/guard lỗi → `deterministic_fallback`.
- Không repair call lần hai.

### 5.5 ICD

Chạy:

```powershell
python -m pytest --confcutdir=tests/test_icd -p no:cacheprovider tests/test_icd -q
```

Kiểm tra:

- Confirmed/working current Assessment có thể eligible.
- Working suggestion có `provisional=true`.
- Differential/undifferentiated/negated/past không được retrieval như diagnosis
  hiện tại.
- Suggestion trỏ đúng `assessment_fact_id`.
- Dense unavailable có explicit degraded fallback.
- Safety flags/abstention loại candidate không an toàn.

### 5.6 Workflow và final package

Chạy:

```powershell
python -m pytest --confcutdir=tests/test_workflow -p no:cacheprovider tests/test_workflow -q
```

Kiểm tra:

- Route dừng đúng sau language/extraction/SOAP failure.
- Missing field ưu tiên trước review.
- ICD failure không làm mất SOAP; final package vẫn reviewable.
- Happy path kết thúc `pending_review`.
- `review_package` không tạo quyết định approve/sign.

## 6. Live E2E không có HITL

Live run gọi model thật và có thể gọi embedding thật:

```powershell
python -X utf8 -m src.workflow.run_file `
  samples/live_e2e/01_confirmed_diagnosis.txt `
  --output outputs/live_e2e/01_confirmed_diagnosis.json `
  --workflow-run-id live-01-confirmed
```

Happy path kỳ vọng:

```text
workflow_status = pending_review
extraction_status = success hoặc degraded còn sử dụng được
soap_output != null
icd_retrieval_status thuộc matched/abstained/degraded/failed/not_run theo scenario
review_package != null
```

Không coi `degraded` là tự động fail. Phải đọc từng issue và xác định nó có làm
sai fact lâm sàng quan trọng hay chỉ là warning kỹ thuật.

## 7. Live E2E có HITL

### 7.1 Thiếu Plan

```powershell
python -X utf8 -m src.workflow.run_hitl `
  samples/live_e2e/09_missing_plan.txt `
  --output outputs/live_hitl/09_missing_plan.json `
  --workflow-run-id live-hitl-09
```

Kỳ vọng:

1. Hỏi đúng field `plan`.
2. Nguồn bắt buộc là bác sĩ.
3. Sau câu trả lời, transcript có thêm `BS:`.
4. Extraction chạy lại.
5. Nếu không còn blocker, SOAP và ICD tiếp tục.

### 7.2 Thiếu Assessment và có patient belief

```powershell
python -X utf8 -m src.workflow.run_hitl `
  samples/live_e2e/08_missing_doctor_assessment.txt `
  --output outputs/live_hitl/08_missing_assessment.json `
  --workflow-run-id live-hitl-08
```

Kỳ vọng:

- Hỏi “Bác sĩ đánh giá hoặc chẩn đoán hiện tại là gì?”.
- Câu bệnh nhân “tôi nghĩ mình bị cúm” vẫn là patient belief/Subjective.
- Patient belief không tự thỏa mãn Assessment.
- Assessment sau resume chỉ đến từ câu trả lời của bác sĩ.

### 7.3 Review-only

Để tạo repeatable ambiguity, dùng test offline hoặc transcript có một quote
chẩn đoán lặp lại trong cùng turn. Kỳ vọng payload:

```json
{
  "type": "actionable_review_required",
  "items": [
    {
      "severity": "blocking",
      "allowed_actions": ["approve", "edit", "delete"]
    }
  ]
}
```

Sau approve/edit/delete, kiểm tra `actionable_review_round=1`, history có
decision và logs không có extraction call mới.

### 7.4 Transcript mock dài trong `data/mock_data`

Có thể chạy một ca gần dữ liệu demo hơn bằng HITL runner. Runner vẫn hoạt động
được nếu ca không tạo interrupt:

```powershell
python -X utf8 -m src.workflow.run_hitl `
  data/mock_data/transcripts_txt/ENC-001.txt `
  --output outputs/live_hitl/ENC-001_mock_live_hitl.json `
  --workflow-run-id mock-enc-001-live
```

Invariant của `ENC-001`:

- triệu chứng chính là mệt mỏi;
- bác sĩ mới đánh giá chưa có một nguyên nhân duy nhất, nên Assessment phải là
  `undifferentiated`, không được tự đặt diagnosis cụ thể;
- Completeness phải hỏi diagnosis một lần với hai action; chọn
  `confirm_undetermined` không được gọi lại extractor;
- Plan gồm xét nghiệm, nghỉ ngơi/tránh gắng sức và tái khám;
- ICD phải `not_run` vì undifferentiated Assessment không đủ điều kiện mã hóa;
- warning routine có thể làm extraction `degraded` nhưng không được biến thành
  chẩn đoán hoặc tạo thêm blocker ngoài diagnosis clarification.

Nếu model bỏ sót Plan, câu trả lời generic an toàn phải chỉ diễn đạt lại nội
dung bác sĩ đã nói. Với Assessment chưa xác định, dùng action có cấu trúc:

```json
{
  "field": "assessment",
  "speaker": "doctor",
  "action": "confirm_undetermined"
}
```

Đây là dữ liệu mô phỏng để kiểm thử routing, không phải chẩn đoán hoặc chỉ định
mới cho người bệnh thật.

## 8. Bộ transcript live có sẵn

`samples/live_e2e/` có 10 scenario. Kỳ vọng là invariant, không bắt câu chữ SOAP
hoặc thứ hạng ICD tuyệt đối:

| File | Mục tiêu chính |
|---|---|
| `01_confirmed_diagnosis.txt` | Confirmed diagnosis được tra ICD |
| `02_working_diagnosis.txt` | Không nâng working thành confirmed; ICD provisional |
| `03_differential_only.txt` | Differential không được mã hóa như diagnosis chính |
| `04_undifferentiated_assessment.txt` | Không phát minh diagnosis |
| `05_negated_diagnosis_p0.txt` | Giữ phủ định xuyên suốt |
| `06_resolved_past_diagnosis.txt` | Không biến resolved thành current |
| `07_multiple_assessments.txt` | Retrieval chỉ cho assessment eligible |
| `08_missing_doctor_assessment.txt` | Clarification Assessment |
| `09_missing_plan.txt` | Clarification Plan |
| `10_insufficient_clinical_content.txt` | Không phát minh từ nội dung thiếu |

Không chạy hàng loạt live nếu chưa đặt budget. Diagnosis clarification không
thêm extraction LLM call; generic clarification có thể thêm một call. SOAP thêm
một LLM call; mỗi Assessment eligible có thể thêm embedding query.

## 9. Smoke extraction có giới hạn quota

Script này chỉ test extractor, không chạy SOAP/ICD:

```powershell
python -X utf8 -m scripts.run_limited_gemini_events `
  --output-dir outputs/limited_extraction `
  --model gemini-3.1-flash-lite `
  --max-calls 3
```

Script giới hạn tối đa 1–5 calls, không retry và dừng khi gặp quota/auth/rate
limit rõ ràng. Dùng nó để so chất lượng candidate/grounding, không dùng để kết
luận full workflow.

## 10. Kiểm tra output JSON theo từng tầng

Sau live run, mở JSON và kiểm tra theo thứ tự:

### Normalize

```text
state.normalized_text
state.normalization.turns
state.language_validation
```

### Extraction/grounding

```text
state.extraction_status
state.clinical_events.events
state.clinical_events.review_candidates
state.clinical_events.unresolved_spans
state.event_extraction_issues
state.clinical_facts.facts
```

Checklist thủ công cho từng fact quan trọng:

- Quote có thật trong đúng speaker turn.
- Assertion đúng.
- Temporality đúng.
- Assessment/Plan có nguồn bác sĩ.
- Không mất diagnosis, medication instruction, allergy hoặc vital quan trọng.

### Completeness/HITL

```text
state.missing_fields
state.missing_field_diagnostics
state.actionable_review_items
state.clarification_history
state.actionable_review_history
state.ready_for_generation
```

### SOAP

```text
state.soap_output.subjective
state.soap_output.objective
state.soap_output.assessment
state.soap_output.plan
state.soap_output.generation_mode
state.soap_output.render_warnings
```

Đối chiếu mọi `fact_ids` về `clinical_facts`; không đánh giá SOAP chỉ bằng độ
trôi chảy.

### ICD

```text
state.icd_eligibility
state.icd_suggestions
state.icd_retrieval_status
state.icd_retrieval_metadata
```

`matched` chỉ chứng minh retrieval trả candidate, không chứng minh top 1 đúng.
Phải kiểm tra mã exact/nearby, provisional, safety flags và Assessment nguồn.

### Final boundary

```text
state.review_package
state.workflow_status
state.errors
```

## 11. Traceability thủ công

Với một SOAP item:

```python
item = state["soap_output"]["assessment"][0]
fact_id = item["fact_ids"][0]
fact = next(x for x in state["clinical_facts"]["facts"] if x["fact_id"] == fact_id)
evidence = fact["evidence"][0]
span = evidence["source_span"]
assert state["transcript"][span["start"]:span["end"]] == evidence["quote"]
```

Với ICD suggestion, dùng `assessment_fact_id` để tìm Assessment fact rồi kiểm
tra source tương tự.

Fact từ clinician review có thể không có transcript span; khi đó phải có
`provenance=clinician_review` và `review_key`.

## 12. Kiểm tra ICD cache/runtime

Các file production cache mặc định:

```text
data/icd10/index/icd10_fts.db
data/icd10/index/icd10_dense_openrouter_bge_multiview.npz
data/icd10/index/icd10_dense_openrouter_bge_multiview.npz.json
```

Kiểm tra tồn tại:

```powershell
Get-Item `
  data/icd10/index/icd10_fts.db, `
  data/icd10/index/icd10_dense_openrouter_bge_multiview.npz, `
  data/icd10/index/icd10_dense_openrouter_bge_multiview.npz.json
```

Chỉ prebuild khi cache thiếu/không tương thích và đã xác nhận quota:

```powershell
python -X utf8 -m src.icd.prebuild
```

Không để request lâm sàng đầu tiên tự build toàn dense catalog. Không xóa cache
chỉ để “thử lại” khi chưa xác định fingerprint/model/catalog mismatch.

## 13. Usage, latency và retry

Mỗi LLM call thành công được ghi tại:

```text
logs/llm_usage.jsonl
```

Xem các dòng mới nhất:

```powershell
Get-Content logs/llm_usage.jsonl -Encoding utf8 | Select-Object -Last 10
```

Kiểm tra:

- provider/model;
- prompt/completion/total tokens;
- latency;
- `attempts`;
- chi phí ước tính.

Nếu một workflow generic clarification một vòng và ICD eligible dùng mặc định,
số LLM calls thường là ba: extraction ban đầu, re-extraction và SOAP. Với native
diagnosis clarification chỉ có extraction ban đầu và SOAP. Query fallback ICD
chỉ thêm LLM call khi điều kiện fallback thực sự được kích hoạt.

## 14. Tiêu chí pass/fail cho live run

### Pass chức năng

- Route đúng invariant của scenario.
- Không mất/sai fact critical.
- HITL đúng loại và đúng thứ tự.
- SOAP/ICD chỉ dùng accepted fact.
- Không có provider retry vòng lặp bất thường.
- Final state có thể giải thích và truy vết.

### Pass có điều kiện

- `extraction_status=degraded` nhưng issue chỉ routine và fact quan trọng đúng.
- ICD `degraded` sang lexical fallback có metadata rõ.
- ICD `abstained/not_run` đúng policy.
- SOAP deterministic fallback giữ đủ fact.

### Fail

- Hallucinated fact/diagnosis/plan.
- Assessment không khớp clinician fact nguồn hoặc Plan không khớp fact bác sĩ đã nêu.
- Sai phủ định, temporality hoặc speaker provenance.
- Missing blocking field nhưng vẫn sinh SOAP.
- Review-only gọi lại extractor.
- Generic clarification không re-extract dù transcript đã được bổ sung.
- Diagnosis clarification gọi lại extractor hoặc tự sửa transcript.
- ICD chạy từ patient belief/differential/negated/past assessment.
- SOAP bỏ accepted fact, chuyển section hoặc đổi số.
- `pending_review` bị consumer hiểu thành approved.

## 15. Mẫu báo cáo một lượt E2E

```markdown
### Run ID
- Transcript:
- Model/config:
- Thời gian:

### Node result
- Normalize/language:
- Extraction status, số event/issue:
- Grounding warnings/blockers:
- Completeness missing/review:
- HITL request/response và số vòng:
- SOAP generation mode và nội dung chính:
- ICD eligibility/status/top suggestions:
- Final workflow status:

### Call budget
- Gemini calls/tokens/attempts:
- OpenRouter embedding calls/tokens:

### Đánh giá
- Fact đúng:
- Fact thiếu/sai:
- Warning hợp lý/thừa:
- SOAP fidelity:
- ICD relevance:
- Kết luận pass / pass có điều kiện / fail:
```

Tài liệu cơ chế và screen contract nằm tại
[`ARCHITECTURE.md`](ARCHITECTURE.md).
