# Báo cáo kỹ thuật RAG ICD-10

Ngày cập nhật: 2026-08-11

Trạng thái: mô tả implementation hiện tại và đề xuất cải tiến tiếp theo

## Mục lục

- [Phạm vi và full workflow](#2-phạm-vi-và-ranh-giới-trách-nhiệm)
- [Dữ liệu, chunking và query](#4-dữ-liệu-catalog-và-tiền-xử-lý)
- [Lexical, embedding và Hybrid RRF](#7-lexical-retrieval)
- [Reranker, abstention và safety](#10-structured-reranker)
- [Benchmark và phương pháp đánh giá](#15-benchmark-hiện-tại)
- [BGE-M3 và lộ trình cải tiến](#17-so-sánh-bge-m3-với-multilingual-e5-small)
- [Lệnh chạy và bản đồ implementation](#20-lệnh-chạy-và-tái-lập-kết-quả)

## 1. Tóm tắt điều hành

Clinical Scribe SOAP không dùng RAG để sinh tự do một mã ICD-10 từ toàn bộ transcript. Hệ
thống trước hết trích xuất các Assessment có bằng chứng, kiểm tra điều kiện được
phép gợi ý mã, sau đó mới chạy retrieval trên từng chẩn đoán. Thiết kế này giảm
phạm vi suy diễn và giữ được liên kết từ mã đề xuất về phát biểu của bác sĩ.

Pipeline ICD mặc định hiện tại là `stage_5_hybrid_rerank`:

```text
Assessment đủ điều kiện
  -> chuẩn hóa query
  -> BM25 Top 50 || Dense embedding Top 50
  -> Reciprocal Rank Fusion (RRF)
  -> structured reranker
  -> confidence abstention
  -> catalog safety
  -> tối đa 5 gợi ý cho clinician review
```

Catalog hiện có 15.843 bản ghi, gồm 13.753 mã chi tiết và 2.090 nhóm ba ký tự.
Mỗi mã ICD là một retrieval unit độc lập; hệ thống không dùng fixed-size chunk,
sliding window hay overlap cho catalog.

Kết quả regression trên 30 query cho thấy Stage 5 đạt Candidate Exact
Recall@50 bằng 1,0000, Exact Top-1 bằng 0,8333 và Unsafe Top-1 bằng 0,0000.
Tuy nhiên, bộ 30 query đã được dùng trong quá trình phát triển alias, reranker và
threshold. Vì vậy đây là regression evidence, không phải ước lượng production
độc lập và con số 100% không được diễn giải thành accuracy 100%.

Model dense mặc định hiện tại là OpenRouter `baai/bge-m3`, chạy qua embeddings API.
Production lưu multi-view embedding float32 trong PostgreSQL/pgvector; cache NPZ chỉ
dùng cho các profile ablation. Production không cần CUDA hay tải model weights.
`intfloat/multilingual-e5-small` được giữ làm benchmark baseline.
Cấu hình mới vẫn phải được đánh giá bằng Recall@5/10, MRR@5, latency và unsafe
rate trên một locked test set; Recall@50 đã hết headroom trên bộ dev nhỏ.

## 2. Phạm vi và ranh giới trách nhiệm

### 2.1 RAG ICD xử lý gì

Đầu vào của retrieval không phải transcript thô mà là một `ClinicalFact` có:

- `category=assessment`;
- `assessment_type=confirmed_diagnosis` hoặc `working_diagnosis`;
- assertion hiện tại và không bị phủ định;
- nguồn bằng chứng hợp lệ từ phát biểu của bác sĩ;
- kết quả ICD eligibility là `eligible`.

Đầu ra là danh sách gợi ý catalog có mã, tên, điểm retrieval, cảnh báo safety,
trạng thái provisional và `assessment_fact_id` để truy ngược bằng chứng.

### 2.2 RAG ICD không xử lý gì

Retrieval không:

- tự tạo chẩn đoán từ triệu chứng;
- mã hóa trực tiếp toàn bộ transcript;
- thay clinician chọn mã cuối cùng;
- tự suy diễn complication, subtype, quan hệ nhân quả hoặc thông tin nhân khẩu
  học không được ghi nhận;
- phê duyệt hay ký hồ sơ.

LLM chịu trách nhiệm nhận diện fact và semantic label. Python chịu trách nhiệm
grounding, eligibility, retrieval, ranking, abstention và safety. Con người chịu
trách nhiệm review quyết định cuối cùng.

## 3. Vị trí của RAG trong full workflow

```text
Transcript tiếng Việt
  -> normalize transcript và speaker turns
  -> language gate
  -> LLM extract clinical facts có evidence span
  -> completeness / clarification nếu thiếu dữ liệu blocking
  -> deterministic SOAP projection
  -> ICD eligibility cho từng Assessment
       -> không eligible: ICD not_run
       -> eligible:
            -> ICD Hybrid RAG Stage 5
            -> review package
  -> clinician review
```

Điểm quan trọng là lỗi extraction có thể làm query thiếu modifier trước khi RAG
bắt đầu. Vì vậy cần đánh giá riêng retrieval từ Assessment chuẩn và full
transcript-to-ICD; hai benchmark không thay thế nhau.

## 4. Dữ liệu catalog và tiền xử lý

### 4.1 Nguồn dữ liệu

Nguồn gốc là `data/icd10/raw/icd10_vi.xlsx`. Converter tạo ra:

- `data/icd10/processed/icd10_vi.jsonl`: source of truth cho runtime;
- `data/icd10/processed/icd10_vi.md`: bản đọc được bởi con người;
- `data/icd10/processed/validation_report.json`: chi tiết cảnh báo;
- `data/icd10/processed/validation_report.md`: tóm tắt validation.

SQLite FTS và dense NPZ là cache có thể tái tạo; NPZ chỉ phục vụ ablation, không
phải dense store của production:

- `data/icd10/index/icd10_fts.db`;
- `data/icd10/index/icd10_dense.npz`;
- `data/icd10/index/icd10_dense.npz.json`.

Validation hiện ghi nhận 15.843 bản ghi mã, không có mã trùng sau chuẩn hóa và
không thiếu mã cha trực tiếp. Các cảnh báo còn lại cần được giữ trong quy trình
data quality, không được im lặng bỏ qua.

### 4.2 Schema retrieval của một ICDRecord

Mỗi record chứa tối thiểu:

```text
record_id, record_type
code, code_normalized
name_vi, name_en
parent_code, parent_name_vi, level
aliases_vi
lexical_text, dense_text, search_text
additional_coding_guidance_vi/en
safety flags
```

Các safety flag gồm `mortality_only`, `not_allowed_as_primary`,
`discouraged_as_primary`, `requires_more_specific_code`, `female_specific` và
`male_specific`.

### 4.3 Alias tiếng Việt

Alias curated nằm tại `config/icd10_aliases_vi.json`. Phiên bản hiện tại mới
bao phủ một số concept phổ biến như I10, E11, J45, N39.0 và E78.5. Alias được
dùng ở ba nơi:

1. mở rộng trường lexical;
2. tạo `dense_text` dễ hiểu hơn;
3. canonicalize query nếu toàn bộ query khớp một tên/alias đã biết.

Catalog fingerprint kết hợp dữ liệu nguồn, retrieval config và index schema.
Khi catalog hoặc alias thay đổi, cache index không còn hợp lệ và phải được build
lại. Đây là hành vi mong muốn để tránh dùng embedding cũ với dữ liệu mới.

## 5. Chunking hiện tại

### 5.1 Document-side chunking

Phương pháp hiện tại là entity-centric multi-view chunking:

```text
1 ICDRecord = 1 entity = tối đa 4 semantic view/vector
```

Ví dụ:

```text
I10    -> một chunk
E11.9  -> một chunk
E11.65 -> một chunk khác
```

Không có:

- `chunk_size` theo token hoặc ký tự;
- overlap;
- sliding window;
- semantic paragraph splitting;
- ghép nhiều mã anh em vào cùng một chunk.

Thiết kế này phù hợp với ontology ICD vì mỗi mã vẫn là một entity nguyên tử. Ghép
nhiều mã vào một vector sẽ làm mất quan hệ một-một giữa vector và mã, đồng thời
làm mờ modifier phân biệt các mã anh em.

### 5.2 Nội dung dense chunk

Các dense view hiện gồm:

```text
canonical: code + name_vi + name_en
alias: name_vi + aliases_vi
hierarchy: name_vi + parent + block
guidance: name_vi + positive coding guidance
```

Exclusion và coding instruction không được đưa vào positive embedding. Exclusion
được dùng làm negative constraint trong reranker; coding instruction được đưa
ra thành cảnh báo cho clinician review.

### 5.3 Query-side segmentation

Full transcript được LLM tách thành các fact. Retriever lặp từng Assessment đủ
điều kiện và tạo query bundle từ `fact.concept`, clause chứa evidence cùng các
modifier nguyên văn. Một transcript có hai chẩn đoán tạo hai retrieval độc lập.
Nếu lần đầu abstain do confidence/specificity, hệ thống có thể dùng structured
LLM fallback để chọn exact modifier quote rồi chạy lại đúng một lần.

### 5.4 Các giới hạn còn lại

- Coding-guidance parser hiện là deterministic marker/rule parser nên guidance
  không chuẩn hóa có thể đi vào nhóm neutral.
- Modifier config tiếng Việt cần tiếp tục được mở rộng trên dev set độc lập.
- LLM fallback chỉ chọn quote nguyên văn và không khắc phục được context nguồn
  thực sự thiếu thông tin.
- Một alias ở mã cha hiện có thể được kế thừa xuống các mã con; điều này tăng
  recall nhưng có thể làm các sibling trở nên quá giống nhau.

### 5.5 One-code-multiple-views đã triển khai

Catalog giữ một entity cho mỗi mã và sinh tối đa bốn semantic views:

```text
Code E11.9
  -> canonical view
  -> alias view
  -> hierarchy view, trọng số 0.9
  -> positive-guidance view
```

Mỗi view có một vector. Điểm dense của mã có thể lấy:

```text
score_dense(code) = max(score(query, positive_view_i))
```

Cache lưu vector float32, record index và view type; retrieval dùng max-score để
một mã chỉ xuất hiện một lần trong candidate list.

## 6. Query normalization

Stage 5 chuẩn hóa query theo các bước:

1. gộp khoảng trắng;
2. bỏ một số prefix như `bệnh nhân được chẩn đoán`, `chẩn đoán là`,
   `assessment:`;
3. fold dấu và chữ hoa/thường để đối chiếu alias;
4. nếu toàn bộ query khớp alias thì trả về canonical term;
5. giữ nguyên query nếu không có mapping chắc chắn.

Normalization hiện không rewrite từng cụm từ nằm bên trong một câu dài. Cách
này tránh thay thế quá mức nhưng giới hạn recall cho query có nhiều modifier và
alias lồng trong câu.

Các query rỗng hoặc quá rộng như `viêm`, `nhiễm trùng` được đánh dấu là
`no_confident_match` hoặc `insufficient_specificity` trước khi trả mã.

## 7. Lexical retrieval

### 7.1 Trình tự tìm kiếm

Lexical branch chạy theo thứ tự:

1. exact code hoặc exact normalized code;
2. exact Vietnamese/English name hoặc exact alias;
3. FTS exact phrase;
4. FTS AND tất cả token;
5. FTS OR nếu AND không có kết quả.

Code-like query được xử lý riêng. Nếu người dùng nhập một chuỗi giống mã ICD
nhưng catalog không có mã đó, branch không mở rộng nó thành một chẩn đoán khác.

### 7.2 Trọng số BM25

SQLite FTS5 dùng tokenizer `unicode61 remove_diacritics 2`. Trọng số hiện tại:

| Field | Weight |
|---|---:|
| code | 12.00 |
| code_normalized | 10.00 |
| name_vi | 8.00 |
| aliases_vi | 7.00 |
| name_en | 3.00 |
| lexical_text | 1.00 |
| context_text (parent/block, không chứa guidance thô) | 0.25 |

Trọng số cao cho code, tên Việt và alias tránh để chapter/block context rộng
lấn át tên chẩn đoán cụ thể.

### 7.3 Vai trò

BM25 mạnh với mã exact, thuật ngữ chính thức, viết tắt/alias đã biết và modifier
lexical. Nó yếu hơn khi query và catalog diễn đạt khác ngôn ngữ hoặc khác từ
vựng. Vì vậy lexical và dense được giữ thành hai branch độc lập.

## 8. Dense embedding retrieval

### 8.1 Model hiện tại

Model production mặc định hiện tại:

```text
baai/bge-m3
```

BGE-M3 tạo vector 1024 chiều. Runtime gọi
`POST https://openrouter.ai/api/v1/embeddings`, nhận `encoding_format=float`, sau đó
chuẩn hóa vector và dùng dot product. BGE-M3 không dùng query/passage prefix:

```text
<grounded dense query>
<ICD semantic view>
```

### 8.2 Embedding được dùng ở bước nào

Embedding chỉ tham gia candidate generation:

```text
query text -> query vector
ICD semantic views -> vector được precompute
normalized dot product -> Dense Top 50
```

Embedding không trực tiếp quyết định mã cuối cùng. Dense Top 50 còn phải qua RRF,
structured reranker, confidence và safety.

### 8.3 Cache và cold start

Dense vector production của toàn catalog được lưu bền vững trong PostgreSQL/pgvector.
Mỗi immutable embedding set có fingerprint gồm catalog, alias/modifier, model,
dimension, normalization và view-builder version. Production phải có
`OPENROUTER_API_KEY` và build catalog embeddings bằng `icd10-indexer` trong deploy
job, thay vì gửi hàng nghìn view trong request đầu tiên.

Nếu active set chưa có hoặc fingerprint thay đổi, indexer tạo/resume một embedding
set mới; online retrieval không tự encode lại toàn bộ catalog.
Benchmark Stage 5 đã ghi nhận cold build 216,6 giây trên môi trường đo hiện tại.
Vì vậy production phải prebuild cache trong ingest/deploy và coi prebuild thất bại
là deploy thất bại; không build trong request đầu tiên. Trong một process,
retriever và ma trận embedding trong RAM được tái sử dụng. Sau prebuild,
mỗi online Assessment chỉ cần một query-embedding request. `/health` chỉ là
liveness check nhanh và không gọi embedding API.

Cache mới lưu embedding float32 cùng record/view mapping. Cache E5 cũ tự mất
hiệu lực do model identifier, embedding schema và view schema đã thay đổi.

### 8.4 Dense fallback

Nếu API key, network, credit, model/provider hoặc cache không khả dụng, Stage 5 chuyển rõ ràng
sang `lexical_rerank_safety_fallback`. Output ghi:

- requested retriever;
- effective retriever;
- dense backend;
- degraded status;
- error message.

Fallback không được báo cáo như kết quả Hybrid hợp lệ trong benchmark.

## 9. Hybrid fusion bằng RRF

Lexical score và cosine score không cùng thang đo. Hệ thống không cộng trực tiếp
hai giá trị mà dùng Reciprocal Rank Fusion:

```text
RRF(d) = sum_b 1 / (k + rank_b(d))
```

Với cấu hình mặc định:

```text
k = 60
lexical Top 50
dense Top 50
fused Top 50
```

Một mã xuất hiện cao ở cả hai branch được ưu tiên. Mã chỉ xuất hiện ở một branch
vẫn có thể đi tiếp, giúp Hybrid tăng recall so với yêu cầu intersection.

Metadata giữ `lexical_rank`, `dense_rank`, `dense_score` và `fused_rrf_score`
để phân tích lỗi.

## 10. Structured reranker

Stage 4 cho thấy candidate recall tăng nhưng Top-1 tăng ít. Nguyên nhân là các mã
ICD anh em có semantic embedding rất gần nhau. Stage 5 thêm structured reranker
để dùng tín hiệu phù hợp với ontology.

### 10.1 Text similarity

Với từng target là tên Việt, alias và tên Anh:

```text
text_score = 0.55 * query_token_coverage
           + 0.25 * target_token_precision
           + 0.20 * phrase_match
```

Lấy target score cao nhất để alias exact không bị pha loãng bởi các tên khác.

### 10.2 Bonus và penalty

Rerank score còn gồm:

- exact code bonus: `+0.50`;
- exact tên/alias bonus: `+0.35`;
- exact-name retrieval bonus: `+0.25`;
- lexical branch evidence: `0.12 / sqrt(lexical_rank)`;
- dense branch evidence: `0.12 / sqrt(dense_rank)`;
- family support bonus, tối đa `+0.12`;
- unspecified phù hợp khi query không có specificity: `+0.14`;
- unsupported modifier penalty: `-0.28` mỗi modifier, tối đa `-0.56`.

Các modifier được kiểm soát hiện gồm abscess, complication, pus, coma,
ketoacidosis, renal failure, pregnancy, neonatal, family history, `other` và
quan hệ nhân quả. Mục tiêu là không chọn một subtype có chi tiết không xuất hiện
trong Assessment.

### 10.3 Giới hạn

Reranker hiện là rule-based và danh sách cue còn hữu hạn. Nó cần test riêng với:

- phủ định phạm vi hẹp;
- viết tắt lâm sàng;
- typo/OCR;
- nhiều modifier đồng thời;
- khác biệt coding convention;
- query tiếng Việt nhưng tên catalog chỉ rõ ở tiếng Anh.

Không được tiếp tục thêm rule dựa trên lỗi của locked test rồi báo cáo lại cùng
test set như một phép đo độc lập.

## 11. Confidence abstention

Sau rerank, hệ thống không bắt buộc phải trả mã. Nó abstain khi:

- query rỗng hoặc quá rộng;
- top rerank score dưới `0.58`;
- top concept là mortality-only hoặc không được dùng làm primary;
- không còn candidate an toàn;
- catalog yêu cầu mã cụ thể hơn nhưng không có mã lá hợp lệ.

Các reason chính:

```text
no_confident_match
insufficient_specificity
no_safe_candidate
requires_more_specific_code
```

Threshold `0.58` hiện được phát triển trên bộ nhỏ, chưa được xem là calibrated
probability. Cần chọn threshold trên validation set độc lập và đánh giá
abstention precision/recall/F1.

## 12. Catalog safety

Safety chạy sau semantic ranking:

- loại `mortality_only`;
- loại `not_allowed_as_primary`;
- loại record có `requires_more_specific_code`;
- giữ mã `discouraged_as_primary` nhưng thêm cảnh báo;
- kiểm soát mã đặc hiệu giới tính nếu có demographic sex;
- nếu chưa có sex, giữ candidate liên quan nhưng yêu cầu xác nhận.

Mã ba ký tự không bị loại chỉ vì độ dài. Catalog flag quyết định mã đó có cần
mức cụ thể hơn hay không; ví dụ I10 vẫn là mã chẩn đoán hợp lệ.

Safety không được dùng để thay một concept exact nhưng unsafe bằng một chẩn đoán
khác family ít liên quan hơn. Trong trường hợp đó hệ thống abstain.

## 13. Output, traceability và degraded mode

Retrieval status có thể là:

| Status | Ý nghĩa |
|---|---|
| `not_run` | Không có Assessment eligible |
| `matched` | Có ít nhất một suggestion |
| `abstained` | RAG chạy nhưng không đủ tin cậy/an toàn |
| `degraded` | Dense không khả dụng, dùng fallback có ghi nhận |
| `failed` | Workflow node gặp lỗi kỹ thuật không phục hồi |

Mỗi suggestion chứa `assessment_fact_id`. Từ đó review layer truy ngược được:

```text
ICD suggestion
  -> Assessment fact
  -> evidence quote
  -> normalized speaker turn
  -> raw transcript span
```

Metadata phục vụ observability gồm normalized query, candidate codes trước
rerank, codes sau rerank, effective retriever, dense backend và error nếu có.

## 14. Các retrieval stage phục vụ ablation

| Stage | Thành phần |
|---|---|
| `stage_1_lexical` | BM25, không catalog safety |
| `stage_2_lexical_safety` | BM25 + safety |
| `stage_3_dense` | Dense embedding + safety |
| `stage_4_hybrid_rrf` | BM25 + Dense + RRF + safety |
| `stage_5_hybrid_rerank` | normalization + BM25 + Dense + RRF + reranker + confidence + safety |

Stage 5 là full ICD retrieval RAG và là default hiện tại. Nó vẫn chưa phải full
transcript-to-ICD benchmark vì extraction và eligibility đã nằm trước đầu vào
của benchmark retrieval.

## 15. Benchmark hiện tại

### 15.1 Dataset

Gold set: `benchmarks/ICD_benchmark/icd_retrieval_benchmark.json`.

- 30 query;
- 24 query có exact-code label;
- 25 query có family label;
- có query matched và query yêu cầu abstention;
- tất cả đang đóng vai trò development/regression set.

### 15.2 Kết quả ablation ngày 2026-08-11

| Metric | BM25 Stage 1 | Hybrid RRF Stage 4 | Full Stage 5 |
|---|---:|---:|---:|
| Candidate exact recall@50 | 0.9583 | 1.0000 | 1.0000 |
| Candidate family recall@50 | 0.9600 | 1.0000 | 1.0000 |
| Exact Top-1 | 0.4167 | 0.4583 | 0.8333 |
| Exact recall@5 | 0.8750 | 0.8750 | 0.9583 |
| Family Top-1 | 0.8400 | 0.8400 | 0.9200 |
| Exact MRR@5 | 0.6090 | 0.6215 | 0.8785 |
| Status accuracy | 0.7667 | 0.7667 | 0.9333 |
| Abstention F1 | 0.0000 | 0.0000 | 0.8333 |
| Unsafe Top-1 | 0.0333 | 0.0000 | 0.0000 |
| Warm median | 37.21 ms | 920.61 ms | 944.12 ms |
| Warm p95 | 46.79 ms | 995.86 ms | 1,149.25 ms |

Dense backend trong các run Stage 4/5 là Transformer thật và không degrade.

### 15.3 Cách diễn giải đúng

`Candidate Exact Recall@50 = 100%` chỉ có nghĩa mã đúng xuất hiện ở đâu đó trong
50 candidate của tất cả case có exact label. Nó không có nghĩa:

- Top-1 đúng 100%;
- quyết định matched/abstain đúng 100%;
- full transcript-to-ICD đúng 100%;
- mô hình tổng quát tốt trên dữ liệu production.

Stage 4 đã đưa mã đúng vào candidate set nhưng xếp hạng cuối còn yếu. Structured
reranker, confidence và safety mới tạo phần lớn cải thiện Stage 5. Bottleneck
trên bộ hiện tại đã chuyển từ Recall@50 sang Top-1, calibration và latency.

### 15.4 Nguy cơ overfit

Nguy cơ overfit cao vì cùng 30 query đã được dùng để:

- thêm alias;
- chỉnh trọng số lexical;
- xây rule reranker;
- chọn confidence behavior;
- sửa safety behavior.

Kết quả phải được ghi là diagnostic/regression result. Không dùng nó làm con số
production hoặc công bố mô hình đã đạt 100%.

## 16. Phương pháp đánh giá đề xuất

### 16.1 Tách dữ liệu

```text
Development set
  -> xây alias, chunk view, feature và rule
Validation set
  -> chọn model, fusion weight và threshold
Locked test set
  -> chạy một lần sau khi đóng băng pipeline
```

Khuyến nghị ban đầu:

- dev: 150-300 case;
- validation: 100-150 case;
- locked test: tối thiểu 200 case;
- split theo patient, không theo note;
- nếu có timestamp, thêm temporal holdout;
- không sửa alias/threshold sau khi xem lỗi test.

Nhãn cần review kép bởi người có năng lực mã hóa/lâm sàng; disagreement phải có
adjudication. Gold có thể chấp nhận nhiều mã khi coding convention cho phép,
nhưng phải tách rõ exact code, acceptable family và forbidden codes.

### 16.2 Retrieval benchmark

Candidate generation:

- Candidate Exact Recall@5/10/50;
- Candidate Family Recall@5/10/50;
- hard-negative Recall@10.

Final ranking:

- Exact Top-1;
- Exact Recall@5;
- Family Top-1/Recall@5;
- Exact MRR@5;
- nDCG@5 nếu có graded relevance.

Calibration và safety:

- status accuracy;
- abstention precision/recall/F1;
- unsafe Top-1 rate;
- unsupported-specificity rate;
- demographic conflict rate.

Hiệu năng:

- cold build time;
- warm median và p95 query latency;
- model load time;
- peak RAM/VRAM cho local baseline, API request count và prompt-token usage cho OpenRouter;
- dense cache/index size;
- fallback rate trong production.

### 16.3 Full RAG benchmark

Full RAG benchmark phải bắt đầu từ transcript, không từ query diagnosis đã được
chuẩn hóa:

```text
Transcript
  -> extraction
  -> eligibility
  -> ICD Stage 5
  -> final suggestions/abstention
```

Mỗi case nên có:

```json
{
  "case_id": "...",
  "patient_split_id": "...",
  "transcript": "...",
  "gold_assessments": [
    {
      "concept": "...",
      "assertion": "present",
      "assessment_type": "confirmed_diagnosis",
      "acceptable_codes": ["..."],
      "forbidden_codes": ["..."]
    }
  ],
  "expected_icd_status": "matched"
}
```

Đánh giá theo tầng:

1. extraction concept/attribute/evidence accuracy;
2. eligibility precision/recall;
3. candidate recall với gold Assessment;
4. end-to-end exact Top-1/Top-5;
5. end-to-end abstention và unsafe rate;
6. latency, token use và provider failure rate.

Error attribution phải xác định lỗi bắt nguồn từ extraction, eligibility,
candidate generation, reranking, confidence hay safety. Chỉ dùng end-to-end
accuracy sẽ không chỉ ra component cần sửa.

### 16.4 Sử dụng MIMIC-IV

MIMIC-IV có thể dùng làm secondary benchmark và nguồn hard negative, không nên
thay locked Vietnamese test set vì khác ngôn ngữ, workflow và coding practice.

Quy trình đề xuất:

1. join note với bảng `diagnoses_icd` bằng `subject_id` và `hadm_id`;
2. chỉ giữ `icd_version=10`;
3. split theo `subject_id`, ưu tiên temporal holdout;
4. chuẩn hóa mã theo catalog đang dùng và ghi nhận mã không có mapping;
5. tách discharge diagnosis/assessment thay vì embedding toàn bộ note;
6. đánh giá multi-label Recall@K, micro/macro F1 và hierarchical metrics;
7. loại leakage từ code hoặc trường nhãn xuất hiện trực tiếp trong input;
8. dùng một phần để mine sibling hard negatives, không đưa patient test vào
   fine-tuning hay alias generation.

MIMIC-IV chủ yếu hữu ích để kiểm tra scale, multi-label và domain hard cases.
Chất lượng tiếng Việt và quyết định abstention vẫn phải đo bằng dữ liệu Việt Nam.

## 17. So sánh BGE-M3 với multilingual-e5-small

| Thuộc tính | multilingual-e5-small baseline | OpenRouter baai/bge-m3 mặc định |
|---|---:|---:|
| Parameters | 118M | 569M |
| Model size FP32 xấp xỉ | 470 MB | 2.27 GB |
| Dense dimension | 384 | 1024 |
| Max context | 512 | 8192 |
| Dense | Có | Có |
| Learned sparse | Không | Có |
| Multi-vector/late interaction | Không | Có |
| Query/passage prefix | Bắt buộc | Không cần |

BGE-M3 hỗ trợ dense, learned sparse và multi-vector từ một model. Với ICD, lợi
ích kỳ vọng là tăng thứ hạng ở Top 5/10 và giữ tín hiệu modifier tốt hơn, đặc
biệt khi dùng multi-view hoặc late interaction. Không có bảo đảm BGE-M3 sẽ cải
thiện full Stage 5 vì reranker hiện đã sửa nhiều lỗi ranking và Candidate
Recall@50 đã đạt 100% trên bộ nhỏ.

### 17.1 Cấu hình hạ tầng dự kiến

Production dùng OpenRouter nên backend web hiện tại không cần GPU. Yêu cầu:

```text
OPENROUTER_API_KEY có credit và quyền gọi baai/bge-m3
outbound HTTPS tới https://openrouter.ai
offline index batch 32, online query batch 1
API timeout 30 giây, SDK retry tối đa 2 lần
provider routing mặc định data_collection=deny, allow_fallbacks=false
```

Catalog ICD là short text nên không cần dùng hết context 8K. Prebuild là bước
bắt buộc để runtime không phải embed lại toàn bộ catalog. GPU 6-8 GB chỉ còn
cần nếu chủ động chuyển `backend=local` cho thử nghiệm.

Vector BGE-M3 1024 chiều lớn khoảng 2,67 lần vector E5-small 384 chiều.
Multi-view còn làm số vector lớn hơn số mã, do đó cache size phải lấy từ
trường `runtime.dense_cache_size_bytes` của benchmark thật. Cache hiện lưu
float32; không suy diễn dung lượng production từ cache E5 lịch sử.

### 17.2 Trạng thái tích hợp

Dense retriever hiện có model profile tương thích cả E5 baseline và BGE-M3:

```text
E5-small:
  query_prefix = "query: "
  passage_prefix = "passage: "

BGE-M3:
  query_prefix = ""
  passage_prefix = ""
```

Đã triển khai:

- backend BGE dense gọi OpenRouter OpenAI-compatible embeddings API;
- model slug `baai/bge-m3`, batch input và `encoding_format=float`;
- cấu hình base URL, timeout, retry, referer/title và batch size;
- embedding schema version mới;
- multi-view cache float32;
- model-specific metadata;
- API request/token metrics trong benchmark;
- explicit lexical fallback nếu OpenRouter/BGE không khả dụng;
- bốn benchmark profile cho E5/BGE single-view/BGE multi-view/query fallback.

### 17.3 Thứ tự thử nghiệm BGE-M3

```text
Experiment A: BM25 + BGE-M3 dense + RRF + current structured reranker
Experiment B: A + multi-view per code
Experiment C: A/B + BGE-M3 late-interaction rerank Top 30
Experiment D: learned sparse thay hoặc bổ sung BM25
```

Không bật dense+sparse+multi-vector cùng lúc ngay từ đầu vì sẽ không biết phần
nào tạo cải thiện và khó kiểm soát latency. Learned sparse và BM25 có nhiều tín
hiệu trùng nhau; cần ablation trước khi giữ cả hai.

## 18. Lộ trình cải tiến ưu tiên

### P0 - Độ tin cậy phép đo

1. Xây validation và locked test theo patient.
2. Mở rộng query type: exact, synonym, typo, abbreviation, modifier, broad,
   negated, history, suspected/differential và demographic.
3. Review gold và adjudicate disagreement.
4. Báo confidence interval bằng bootstrap.
5. Đóng băng test trước khi tuning tiếp.

### P1 - Chất lượng retrieval tiếp theo

1. Chạy ablation BGE-M3 single-view/multi-view/query fallback qua cùng OpenRouter provider.
2. Review các guidance bị parser xếp `neutral_guidance` và cập nhật rule trên dev set.
3. Mine hard negatives trong cùng family ICD.
4. Calibrate threshold trên validation set.
5. Chỉ thử learned sparse/late interaction sau khi ablation dense multi-view đủ rõ.

### P2 - Hiệu năng và vận hành

1. Lưu embedding float32.
2. Prebuild catalog embedding/index trong deploy.
3. Tái sử dụng API client và ma trận embedding trong process.
4. Đo latency, request count, token usage và chi phí OpenRouter.
5. Ghi fallback rate, no-match rate và latency histogram.
6. Alert nếu effective retriever khác requested retriever.

### P3 - Học theo domain

Chỉ fine-tune sau khi có đủ dữ liệu review:

- positive: query/assessment và đúng ICD concept;
- hard negative: sibling cùng family hoặc subtype có modifier không được hỗ trợ;
- cross-lingual positive: Việt-Anh cùng concept;
- không dùng locked test cho mining/fine-tuning;
- so sánh pretrained với fine-tuned bằng cùng evaluation protocol.

## 19. Quality gates đề xuất

Chỉ áp dụng khi locked test có tối thiểu 200 case được review:

| Metric | Gate ban đầu |
|---|---:|
| Candidate exact Recall@50 | >= 0.95 |
| Candidate exact Recall@10 | >= 0.90 |
| Exact Top-1 | >= 0.80 |
| Exact Recall@5 | > 0.80 |
| Abstention recall | >= 0.90 |
| Unsafe Top-1 | 0.00 |
| Warm p95 retrieval | < 500 ms |
| Modifier LLM không grounded được chấp nhận | 0 |

Benchmark tự động chỉ bật gate khi case có `split=locked_test` hoặc
`locked=true`; bộ 30 case `dev` sẽ trả `quality_gates.eligible=false`.

Nếu accuracy và safety đạt gate nhưng latency chưa đạt, ưu tiên tối ưu cache,
dtype và serving trước khi giảm safety/reranker.

## 20. Lệnh chạy và tái lập kết quả

Chạy full ICD RAG Stage 5:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.icd.benchmark `
  --stage stage_5_hybrid_rerank `
  --profile pgvector `
  --output outputs\icd_stage5_benchmark.json
```

Thiết lập OpenRouter trong `.env` hoặc secret manager:

```dotenv
OPENROUTER_API_KEY=sk-or-v1-...
ICD_RETRIEVAL_CONFIG_PATH=config/icd_retrieval.yaml
```

Cấu hình mặc định:

```yaml
dense:
  backend: openrouter
  model_identifier: baai/bge-m3
  api_base_url: https://openrouter.ai/api/v1
  api_timeout_seconds: 30
  api_max_retries: 2
  api_data_collection: deny
  api_allow_fallbacks: false
  api_provider_order: []
  index_batch_size: 32
  query_batch_size: 1
  multi_view: true
```

Build/resume semantic index production trong PostgreSQL/pgvector:

```bash
docker compose --env-file .env --profile icd10-indexing run --rm icd10-indexer
```

Chạy toàn bộ ablation:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.icd.benchmark `
  --stage stage_5_hybrid_rerank `
  --profile all `
  --output outputs\icd_embedding_ablation.json
```

Bốn profile NPZ là `e5_single`, `bge_single`, `bge_multiview` và
`bge_multiview_query_fallback`. Profile production mặc định là `pgvector`. Cấu hình
runtime mặc định nằm trong `config/icd_retrieval.yaml`.

Chạy test ICD:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_icd -q
```

Chạy ICD và workflow regression:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_icd tests\test_workflow -q
```

Khi dense backend unavailable, benchmark phải ghi `environment_blocked` hoặc
degraded fallback phù hợp. Không dùng kết quả fallback làm điểm dense/hybrid.

Render/Docker CPU hiện tại có thể dùng backend này, nhưng phải inject
`OPENROUTER_API_KEY`, cho phép outbound HTTPS và chạy prebuild thành công. Thiếu key,
hết credit, timeout, rate limit hoặc provider unavailable sẽ làm Stage 5 degrade có
metadata sang lexical; không được báo cáo kết quả đó như Hybrid BGE hợp lệ.

Query online chỉ gồm concept và grounded scoped context, nhưng vẫn có thể là
dữ liệu y tế nhạy cảm. `data_collection=deny` là hàng rào kỹ thuật, không
thay thế phê duyệt bảo mật/pháp lý, DPA/BAA và chính sách lưu trữ dữ liệu
của đơn vị. Nên pin `api_provider_order` sau khi compliance và benchmark duyệt;
thay đổi provider routing sẽ tự invalidate dense cache.

## 21. Bản đồ implementation

| Thành phần | File |
|---|---|
| Workflow topology | `src/workflow/graph.py` |
| ICD workflow node | `src/workflow/nodes/icd.py` |
| Eligibility | `src/icd/eligibility.py` |
| Retrieval stages và RRF | `src/icd/retrieval.py` |
| Query normalization và retrieval fields | `src/icd/text.py` |
| SQLite catalog/FTS | `src/icd/index.py` |
| BM25 branch | `src/icd/lexical.py` |
| Dense embedding/cache | `src/icd/dense.py` |
| Dense runtime config | `config/icd_retrieval.yaml` |
| OpenRouter setup | `docs/ai-integration/OPENROUTER_BGE_SETUP.md` |
| Structured reranker/confidence | `src/icd/rerank.py` |
| Catalog safety | `src/icd/safety.py` |
| Models/metadata | `src/icd/models.py` |
| Catalog converter | `src/icd10_data/converter.py` |
| Benchmark runner | `src/icd/benchmark.py` |
| Alias config | `config/icd10_aliases_vi.json` |
| Gold retrieval set | `benchmarks/ICD_benchmark/icd_retrieval_benchmark.json` |
| Evaluation protocol | `docs/evaluation/icd_rag_evaluation.md` |
| Current result summary | `eval/results/icd_rag_report.md` |

## 22. Kết luận

Kiến trúc hiện tại đã đi đúng hướng ở ba điểm: retrieval chỉ chạy trên
Assessment có bằng chứng, catalog dùng one-code-one-chunk và final result đi qua
abstention/safety trước clinician review. Hybrid dense+BM25 đã giải quyết phần
lớn candidate recall trên bộ regression; bottleneck còn lại là sibling ranking,
calibration, dữ liệu đánh giá độc lập và latency.

Ưu tiên tiếp theo không phải tăng `chunk_size` hay chỉ thay model lớn hơn. Thứ tự
đúng là khóa benchmark mới, thêm multi-view theo từng mã, benchmark BGE-M3 dense
với E5-small, sau đó mới thử late interaction hoặc fine-tuning bằng hard
negative. Chỉ lựa chọn cấu hình production khi cải thiện Top-5/Top-1 và
abstention trên locked test mà vẫn giữ unsafe rate bằng 0 và đạt SLO latency.

## Tài liệu tham khảo ngoài dự án

- BGE-M3 model card: <https://huggingface.co/BAAI/bge-m3>
- BGE-M3 documentation: <https://bge-model.com/bge/bge_m3.html>
- OpenRouter BGE-M3: <https://openrouter.ai/baai/bge-m3>
- OpenRouter embeddings API: <https://openrouter.ai/docs/api/reference/embeddings>
- Multilingual E5-small model card:
  <https://huggingface.co/intfloat/multilingual-e5-small>
- MIMIC-IV documentation: <https://physionet.org/content/mimiciv/>
