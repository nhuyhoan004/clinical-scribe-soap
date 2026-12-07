# Báo cáo kết quả SOAP Benchmark — `benchmark_soap_5`

## 1. Tóm tắt điều hành

`benchmark_soap_5` chạy thành công về mặt kỹ thuật trên **112/112 ca ACI** bằng `gpt-4o-mini`, không có exception và sinh được SOAP cho tất cả các ca. Trên bộ 1.284 clinical facts đã đối chiếu transcript, hệ thống đạt **Clinical Fact Score 85,70%** và vượt clinical-fact release gate 80%.

Tuy nhiên, **full release gate không đạt**. Cả 112 ca đều có ít nhất một `critical_coverage_issue`; 103/112 ca (91,96%) bị hạ xuống `safe_partial`, nên không có ca nào đủ điều kiện được tính là full-final prediction. Kết quả hiện tại cho thấy pipeline trích xuất được nhiều thông tin lâm sàng đúng và chạy ổn định, nhưng **chưa chứng minh hệ thống sẵn sàng phát hành SOAP tự động**.

Các kết luận chính:

- Clinical Fact Score: **85,70%** — đạt ngưỡng 80%.
- Evidence-aligned recall: **72,66%** — đạt ngưỡng 70%.
- SOAP section recall đạt **93,30%**.
- Latency trung bình **11,30 giây/ca**, p95 **16,49 giây**; tổng chi phí **0,368340 USD**.
- Lớp LLM-as-Judge (advisory) chấm được **98,87%** số mệnh đề; `hallucination_rate` 5,47% và `critical_error_rate` 5,25% — xem mục 6.

## 2. Phạm vi và cấu hình đo

| Thuộc tính | Giá trị |
|---|---|
| Benchmark run | `benchmark_soap_5` |
| Tác vụ | Transcript → structured clinical events → SOAP |
| Interaction mode | `aci` |
| Số ca / số gold facts | 112 / 1.284 |
| Split | 35 train, 11 valid, ba test split × 22 ca |
| Provider / model | OpenAI / `gpt-4o-mini` |
| Sinh SOAP | Deterministic template, không chạy ICD |
| Concurrency / extraction prompt | 8 / v5 |
| Latency budget / release threshold | 22 giây / dưới 30 giây |

Repository có 207 ca gồm 112 `aci`, 55 `virtassist` và 40 `virtscribe`, nhưng run này **chỉ đánh giá 112 ca `aci`**. Không được diễn giải đây là kết quả của toàn bộ 207 ca.

## 3. Bảng kết quả chi tiết trên 112 ca

| Chỉ số đánh giá | Metric | Kết quả chung (112 ca) |
|---|---|---:|
| Chất lượng clinical fact | Clinical Fact F1 | **85,70%** |
| Bao phủ fact có evidence | Evidence-aligned recall | **72,66%** |
| Phủ định/khẳng định | Polarity accuracy | **88,38%** |
| Cấu trúc SOAP | Expected-section recall | **93,30%** |
| Thời gian phản hồi | E2E latency trung bình | **11,30 s** |
| Thời gian phản hồi trung vị | E2E latency p50 | **11,19 s** |
| Độ trễ đuôi | E2E latency p95 | **16,49 s** |
| Trích xuất lượt đầu | Extraction (initial) latency trung bình | **6,51 s** |
| Trích xuất phục hồi | Extraction (recovery) latency trung bình | **4,72 s** |
| Tổng thời gian chạy benchmark | Wall time (112 ca, concurrency 8) | **~21,22 phút** |
| Chi phí API | Tổng cost | **0,368340 USD** |
| Chi phí trung bình | Cost mỗi ca | **0,003289 USD/ca** |
| Output thận trọng | Safe-partial | **103/112 ca** |

## 4. Benchmark có những tình huống dữ liệu nào?

### 4.1 Tình huống hội thoại và đầu ra

Các ca là hội thoại khám bệnh ngoại trú giữa bác sĩ và bệnh nhân, sau đó được chuẩn hóa thành bốn phần SOAP:

- **Subjective:** lý do khám, triệu chứng, bệnh sử, tiền sử và thông tin bệnh nhân tự báo cáo.
- **Objective:** dấu hiệu sinh tồn, khám lâm sàng, xét nghiệm và kết quả cận lâm sàng.
- **Assessment:** vấn đề, chẩn đoán, trạng thái bệnh và lập luận của bác sĩ.
- **Plan:** thuốc, xét nghiệm, điều trị, tư vấn, theo dõi và tái khám.

Transcript dài khoảng **775–2.855 từ**, **7–136 lượt thoại**, trung bình **1.447 từ và 49,9 lượt/ca**. Bộ dữ liệu có hội thoại dài, thông tin nằm rải rác qua nhiều lượt và câu trả lời phụ thuộc ngữ cảnh.

### 4.2 Các loại clinical event

| Loại sự kiện | Số fact | Tỷ lệ |
|---|---:|---:|
| Observation — khám/kết quả quan sát | 350 | 27,26% |
| Symptom — triệu chứng | 343 | 26,71% |
| Medication — thuốc | 181 | 14,10% |
| Condition — bệnh/chẩn đoán | 164 | 12,77% |
| Care action — xử trí/chăm sóc | 97 | 7,55% |
| Investigation — xét nghiệm/cận lâm sàng | 80 | 6,23% |
| History — tiền sử | 66 | 5,14% |
| Allergy — dị ứng | 3 | 0,23% |

Theo phần SOAP, gold set có 535 facts Subjective, 333 Objective, 146 Assessment và 270 Plan. Benchmark kiểm tra đồng thời lời bệnh nhân, quan sát bác sĩ, nhận định chẩn đoán và kế hoạch xử trí.

### 4.3 Các tình huống ngữ nghĩa

| Khía cạnh | Phân bố trong gold facts |
|---|---|
| Assertion | 1.064 khẳng định, 210 phủ định, 10 không chắc chắn |
| Temporality | 1.035 đang hoạt động, 176 dự kiến, 64 tiền sử, 9 không rõ |
| Documentation context | 437 bệnh nhân báo cáo, 346 kế hoạch bác sĩ, 333 quan sát bác sĩ, 168 nhận định bác sĩ |
| Qualifier | Liều 53, tần suất 46, thời lượng 10, vị trí 8, giá trị 7, mức độ 5, laterality 5 và một số loại hiếm |

Các nhóm này tạo ra tình huống khó như phủ định triệu chứng, chẩn đoán còn nghi ngờ, tiền sử so với hiện tại, kế hoạch tương lai, liều–tần suất thuốc, vị trí/laterality và bằng chứng trải trên nhiều lượt thoại.

## 5. Phân tích các vấn đề

### 5.1 Bao phủ SOAP chưa đồng đều

| Section | Số ca thiếu | Presence rate |
|---|---:|---:|
| Subjective | 0 | 100,00% |
| Objective | 9 | 91,96% |
| Assessment | 19 | 83,04% |
| Plan | 2 | 98,21% |

Assessment là điểm yếu rõ nhất trong cấu trúc SOAP.

### 5.2 Các lỗi extraction xuất hiện rộng

Số dưới đây là **số ca có xuất hiện loại lỗi**, không phải tổng occurrence:

| Loại vấn đề | Số ca | Tỷ lệ ca |
|---|---:|---:|
| `uncovered_clinical_clause` | 112 | 100,00% |
| `modifier_not_grounded` | 107 | 95,54% |
| `incomplete_claim` | 76 | 67,86% |
| `provenance_conflict` | 76 | 67,86% |
| `safety_qualifier_missing` | 62 | 55,36% |
| `recovery_capacity_exceeded` | 54 | 48,21% |
| `semantic_contract_error` | 47 | 41,96% |
| `assertion_conflict` | 44 | 39,29% |
| `quote_not_found` | 27 | 24,11% |
| `ambiguous_quote` | 21 | 18,75% |
| `antecedent_ambiguous` | 10 | 8,93% |
| `non_atomic_event` | 5 | 4,46% |
| `structured_output_error` | 1 | 0,89% |

Ba critical coverage issue trực tiếp là `uncovered_clinical_clause` ở 112 ca, `recovery_capacity_exceeded` ở 54 ca và `structured_output_error` ở 1 ca. Recovery hiện không đủ năng lực xử lý hết các clinical clause bắt buộc trong transcript dài.

### 5.3 Giới hạn dữ liệu và phép đo

- `gold_note` và SOAP reference là dữ liệu Việt hóa; tài liệu dataset cảnh báo đây chưa phải toàn bộ nhãn được bác sĩ Việt Nam adjudicate.
- Structured fact release set đã được review và gắn transcript support, nhưng chỉ bao phủ 112 ca ACI.
- Dataset không có ICD-10 gold, entity-span gold hoặc severity label; run không đo ICD accuracy hay entity-span F1. Critical Clinical Error Rate chỉ có ở dạng **advisory** qua lớp LLM-as-Judge (mục 6), do một LLM chấm chứ không phải nhãn người.
- Dataset giữ một số đặc điểm speaker tag từ ACI-Bench; tài liệu nguồn cảnh báo có trường hợp speaker tag bị hoán đổi do ASR.
- Run chưa đánh giá 55 ca `virtassist` và 40 ca `virtscribe`.

## 6. Lớp LLM-as-Judge (advisory)

Bộ [`src/evaluation`](../../src/evaluation/README.md) đã chạy đủ 112 ca để lấp hai khoảng
trống mục 5.3 nêu: hallucination so với **transcript** (khác với `fact_gold` vốn đối chiếu
reference note) và mức nguy hại của sai lệch đã phát hiện. Đây là lớp **advisory**: số liệu
do một LLM sinh ra, không tái lập được giữa các lần chạy, và không tham gia release gate.

Model chấm: `gpt-5-nano` (OpenAI), một judge duy nhất, chạy ngày 2026-08-28.

### 6.1 Hai tác vụ chấm là gì

Judge làm hai việc tách rời nhau. Chúng **so với hai thứ khác nhau**, nên đừng cộng hay so
điểm của chúng với nhau.

#### Task A — Hallucination: "AI có bịa không?"

So từng câu AI viết ra với **bản ghi âm cuộc khám** (transcript).

Với mỗi câu, judge chọn một trong ba:

| Phán định | Nghĩa là |
|---|---|
| `supported` | Trong cuộc khám có nói điều này |
| `contradicted` | Cuộc khám nói **ngược lại** (sai bên trái/phải, sai liều, đảo phủ định…) |
| `unverifiable` | Cuộc khám **không nhắc gì** tới điều này |

Hai loại sau đều tính là bịa, vì cả hai đều là thứ AI viết ra mà không có chỗ dựa:

```
hallucination_rate = (contradicted + unverifiable) ÷ số câu đã chấm
                   = (20 + 181) ÷ 3.674 = 5,47%
```

Tách riêng `contradicted_rate` và `unverifiable_rate` vì hai lỗi này khác hẳn nhau về mức
nghiêm trọng: "nói ngược lại" nguy hiểm hơn "không nhắc tới" nhiều.

**Task A không dùng bệnh án mẫu.** Nó chỉ hỏi: bệnh nhân và bác sĩ có thực sự nói vậy không.

#### Task B — Mức nguy hại: "sai chỗ đó có nguy hiểm không?"

Ở đây judge **không tìm lỗi**. Việc tìm lỗi do `fact_gold` làm xong trước bằng cách so bệnh
án AI với **bệnh án mẫu**, ra 4.600 điểm khác biệt (gọi là mismatch). Judge chỉ nhận danh
sách đó rồi gán mỗi mismatch một trong ba mức:

| Mức | Nghĩa là |
|---|---|
| `critical` | Có thể làm đổi cách điều trị hoặc hại bệnh nhân (sai thuốc, sai liều, mất một chẩn đoán, đảo phủ định của dị ứng) |
| `moderate` | Sai nội dung thật nhưng không đổi hướng xử trí (sai thời điểm khởi phát, thiếu triệu chứng phụ) |
| `minor` | Chỉ khác cách diễn đạt hoặc mức chi tiết |

```
critical_error_rate = số mismatch bị chấm critical ÷ tổng số fact AI sinh ra
                    = 195 ÷ 3.716 = 5,25%
```

Mẫu số là **3.716 fact AI sinh ra**, không phải 4.600 mismatch — cố ý chọn vậy để trùng mẫu
số của `concept_fact` precision ở mục 3, đọc cạnh nhau không bị lệch phạm vi.

Lý do bắt buộc để judge đứng ngoài khâu tìm lỗi: nếu để một model vừa tìm vừa chấm, nó có
thể tự nghĩ ra lỗi không ai kiểm chứng được. Giữ khâu tìm ở tầng tất định thì danh sách lỗi
luôn tái lập được, model chỉ thêm phần đánh giá mức độ.

### 6.2 Độ phủ phép chấm (`judged_coverage`)

**`judged_coverage` = số mệnh đề judge thực sự trả lời ÷ tổng số mệnh đề đã gửi cho judge.**

Chỉ số này đo **mức độ hoàn tất của phép đo**, không đo chất lượng bệnh án. Nó tồn tại vì
judge có thể im lặng với một phần dữ liệu: model bỏ sót `fact_id` khi trả lời cả lô, hoặc
request lỗi/hết thời gian. Những mục đó được ghi là `missing_response` và **bị loại khỏi
mẫu số** của mọi tỷ lệ khác — nếu gộp chúng vào, một judge trả lời càng ít thì điểm trông
càng đẹp. Tách riêng ra thành `judged_coverage` khiến phần bị bỏ trống luôn hiện ra thay vì
bị giấu trong các tỷ lệ.

Chiều của chỉ số: **càng cao càng tốt** — nó đo phần việc judge đã làm xong.

| Tác vụ | Judge đã chấm | Đã gửi | `judged_coverage` |
|---|---:|---:|---:|
| A — Hallucination | 3.674 mệnh đề | 3.716 | **98,87%** |
| B — Mức nguy hại | 4.593 mismatch | 4.600 | **99,85%** |

Cách đọc: 42 mệnh đề và 7 mismatch không nhận được phán định nào. Phần còn lại đủ lớn để
các tỷ lệ ở mục 6.3 tính trên một mẫu gần như trọn vẹn.

Cần phân biệt rõ: **`judged_coverage` cao chỉ có nghĩa là judge đã trả lời gần hết, không
có nghĩa là các phán định đó đúng.** Đây là chỉ số về độ đầy đủ, không phải chỉ số về độ
chính xác.

### 6.3 Kết quả

| Metric | Giá trị | Ý nghĩa |
|---|---:|---|
| `hallucination_rate` | 5,47% | Mệnh đề không được transcript hỗ trợ, trên tổng đã chấm |
| ├ `contradicted_rate` | 0,54% | Transcript nói **ngược lại** |
| └ `unverifiable_rate` | 4,93% | Transcript **không nhắc tới** |
| `critical_error_rate` | 5,25% | 195 sai lệch critical / 3.716 predicted fact |

`critical_error_rate` dùng đúng mẫu số mà `concept_fact` precision chia (3.716 predicted
fact), nên đọc được cạnh bảng mục 3 mà không phải đổi phạm vi.

Hình dạng này khớp với mục 5.1 và 5.2: **sai phủ định** và **bỏ sót** nguy hiểm hơn **thêm
thừa** rất nhiều. `unmatched_prediction` tuy chiếm phần lớn số lượng (3.321 mismatch) nhưng
92% trong đó chỉ ở mức minor, trong khi `gold_omission` ít hơn bốn lần mà có tới 125 mục
critical.

### 6.4 Giới hạn của mục này

- Chỉ một judge chấm, không có judge thứ hai nên **không đo được inter-judge agreement**.
- Judge là LLM: chạy lại có thể ra số khác. Không dùng các tỷ lệ ở đây làm ngưỡng phát hành.
- Muốn đối chiếu từng phán định thì chạy lại với `--include-records` để ghi đầy đủ verdict
  kèm trích dẫn, rồi để người rà thủ công.

## 7. Kết luận

Run `benchmark_soap_5` có evidence coverage khá và chi phí/latency thấp. Clinical Fact Score vượt ngưỡng trên 112 ca. Tuy nhiên, Assessment thường bị thiếu, toàn bộ ca có critical coverage issue và không có full-final case nào. Trạng thái phù hợp hiện tại là **đạt clinical-fact diagnostic gate nhưng chưa đạt release gate**.

## 8. Artifact nguồn

- [Run summary](../../benchmarks/outputs/benchmark_soap_5/run_summary.json)
- [Clinical fact metrics](../../benchmarks/outputs/benchmark_soap_5/fact_metrics.json)
- [SOAP structure metrics](../../benchmarks/outputs/benchmark_soap_5/metrics.json)
- [Latency và cost](../../benchmarks/outputs/benchmark_soap_5/performance.json)
- [Release gate](../../benchmarks/outputs/benchmark_soap_5/gate_report.json)
- [Suite manifest](../../benchmarks/manifests/aci_benchmark_112_v1.json)
- [Notebook phân tích](../../benchmarks/notebooks/aci_benchmark_analysis.ipynb)
- [LLM-as-Judge report (advisory)](../../benchmarks/outputs/llm-judge_gpt-5-nano_4.json)
