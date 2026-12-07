# Báo cáo benchmark ICD `benchmark_icd_4`

## 1. Tóm tắt

Benchmark đánh giá khả năng ánh xạ từng chẩn đoán trong phần Assessment sang mã ICD-10 Việt Nam. Run `benchmark_icd_4` xử lý thành công **197 query từ 112 ca ACI** bằng cấu hình `stage_5_hybrid_rerank`, dense backend `pgvector` và catalog gồm **15.843 mã**.

Đây là kết quả **diagnostic**, chưa phải bằng chứng release. Bộ đánh giá hiện có **0 locked case**, trong khi quality gate yêu cầu tối thiểu 200 locked cases; vì vậy `quality_gates.eligible=false` và `quality_gates.passed=false` không được diễn giải là một release test hợp lệ đã thất bại.

## 2. Phạm vi và cấu hình

| Thuộc tính | Giá trị |
|---|---|
| Artifact | `benchmarks/outputs/benchmark_icd_4.json` |
| Stage | `stage_5_hybrid_rerank` |
| Profile / dense backend | `pgvector` / `pgvector` |
| Trạng thái môi trường | Hoạt động, không bị chặn |
| Catalog | ICD-10-VI, 15.843 record |
| Catalog schema | `icd-fts-v5` |
| Dữ liệu | 197 Assessment query từ 112 ca ACI |
| Candidate pipeline | Query normalization + BM25 + Dense + RRF |
| Final pipeline | Structured reranker + confidence abstention + catalog safety |
| LLM fallback | Không được gọi trong run này |

Đơn vị đánh giá là **một problem trong Assessment**, không phải toàn bộ encounter hay toàn bộ discharge note. Mỗi query giữ `case_id`, vị trí Assessment và split gốc để truy vết về SOAP benchmark.

## 3. Bộ dữ liệu đánh giá

| Thành phần | Số lượng |
|---|---:|
| Tổng query | 197 |
| Ca ACI nguồn | 112 |
| Query có exact-code evaluation | 132 |
| Query có family evaluation | 197 |
| `exact_diagnosis` | 154 |
| `underspecified` | 30 |
| `working_diagnosis` | 13 |
| Expected status `matched` | 194 |
| Expected status `insufficient_specificity` | 3 |
| Locked case | 0 |

Phân bố split:

| Split | Số query |
|---|---:|
| `train` | 56 |
| `valid` | 20 |
| `clinicalnlp_taskB_test1` | 37 |
| `clinicalnlp_taskC_test2` | 43 |
| `clef_taskC_test3` | 41 |

Query chỉ có acceptable prefix hoặc không thuộc `exact_diagnosis` vẫn được tính trong family evaluation nhưng không được đưa vào mẫu exact-code evaluation. Ba query thiếu độ đặc hiệu có expected status là `insufficient_specificity`.

## 4. Kết quả retrieval

### 4.1 Candidate generation

| Chỉ số | Kết quả |
|---|---:|
| Candidate exact recall@5 | **75,76%** |
| Candidate exact recall@10 | **81,82%** |
| Candidate exact recall@50 | **89,39%** |
| Candidate family recall@5 | **79,70%** |
| Candidate family recall@10 | **82,23%** |
| Candidate family recall@50 | **93,40%** |

Candidate family recall@50 đạt 93,40%, cho thấy candidate generator thường tìm được đúng họ mã khi mở rộng danh sách. Tuy nhiên candidate exact recall@50 chỉ đạt 89,39%, nên một phần lỗi đã xuất hiện trước reranker.

## 5. Hiệu năng

| Chỉ số | Kết quả |
|---|---:|
| Cold-start latency | **3.334,95 ms** |
| Warm median latency | **1.696,72 ms** |
| Warm p95 latency | **2.401,88 ms** |
| Embedding API requests | **198** |
| Embedding prompt tokens | **1.892** |
| Dense cache size | **127.197.984 bytes** |
| CUDA peak memory | **0 bytes** |

Warm p95 hiện cao hơn ngưỡng đề xuất 500 ms (và cao hơn run trước, 2.162,23 ms). Run sử dụng embedding API và không dùng CUDA.

## 7. Kết luận và ưu tiên tiếp theo

Ưu tiên tiếp theo:

1. Phân tích lỗi candidate exact bị mất trước top-50 theo query type và split.
2. Điều tra reranker trên các ca candidate đúng nhưng bị đẩy khỏi top-5, ưu tiên family recall@5.
3. Sửa calibration/abstention cho nhóm thiếu specificity.
4. Giảm unsafe top-1 về 0 trước khi cân nhắc release.
5. Clinical adjudication và khóa tối thiểu 200 case độc lập.
6. Tối ưu warm p95 sau khi chốt chất lượng retrieval (đã tăng so với run trước, cần theo dõi).

## 8. Chạy lại benchmark

Từ virtual environment của project:

```powershell
$env:DATABASE_URL="postgresql+psycopg://clinical:clinical@localhost:5432/clinical_notes"
.\.venv\Scripts\python.exe -X utf8 -m benchmarks.run_benchmarks all
```

Lệnh mặc định chạy toàn bộ ICD gold bằng Stage 5 + pgvector và lưu report mới tại `benchmarks/outputs/benchmark_icd_<n>.json` mà không ghi đè artifact cũ.

## 9. Artifact nguồn

- [Kết quả benchmark ICD](../../benchmarks/outputs/benchmark_icd_4.json)
- [Nhãn benchmark ICD](../../benchmarks/ICD_benchmark/icd_retrieval_benchmark.json)
- [Suite manifest ACI](../../benchmarks/manifests/aci_benchmark_112_v1.json)
- [Notebook phân tích](../../benchmarks/notebooks/aci_benchmark_analysis.ipynb)
