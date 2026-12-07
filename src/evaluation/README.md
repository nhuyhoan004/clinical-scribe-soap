# LLM-as-Judge cho SOAP (lớp chẩn đoán bổ trợ)

Module này **không thay** `benchmarks/metrics/fact_gold.py`. Báo cáo fact-gold ghi rõ
`"not_used": "No sentence token-overlap, ROUGE, embedding similarity or model-as-judge is used."`
và điều đó phải giữ nguyên: release gate mất ý nghĩa ngay khi một con số không tái lập được
bị trộn vào. Mọi số ở đây là **advisory**, luôn đi kèm cờ `llm_judged: true`.

Phạm vi đúng bằng hai khoảng trống mà `METRICS.md` đã liệt kê là "chưa có nhãn":

| Tác vụ | Đo cái gì | Vì sao metric tất định không làm được |
|---|---|---|
| A. Hallucination | Mệnh đề AI sinh ra có được **transcript** hỗ trợ không | `fact_gold` đối chiếu với **reference note**, nên unmatched prediction không đồng nghĩa hallucination |
| B. Severity | Một sai lệch **đã phát hiện** nguy hại tới đâu | Benchmark không có nhãn error-type/severity |

Ở tác vụ B, model **không** được quyết định "có sai hay không" — việc đó do `fact_gold`
làm xong trước. Model chỉ gán mức nguy hại. Giữ khâu phát hiện ở tầng tất định là thứ
ngăn một model không tái lập được tự bịa ra phát hiện mới.

## Chọn / đổi model chấm

Cấu hình nằm ở [judge.yaml](judge.yaml), loader là [config.py](config.py). Sửa file này là
cách đổi model chính thức — để một report tái lập được từ cấu hình đã commit, chứ không phải
từ mớ flag ai đó gõ lúc chạy.

```yaml
primary:
  provider: openai
  model: gpt-5.6
secondary:
  provider: gemini
  model: gemini-3.5-flash
```

Provider hợp lệ lấy từ `src/llm/factory.py`: `openai`, `gemini`, `groq`, `openrouter`.

### API key

**Không đặt key trong `judge.yaml`.** Judge dùng chung `get_llm_provider` với workflow, nên key
đọc từ `.env` theo đúng provider đã chọn (xem `.env.example`):

| `provider` | Biến môi trường |
|---|---|
| `openai` | `OPENAI_API_KEY` (kèm `OPENAI_BASE_URL` nếu đi qua proxy) |
| `gemini` | `GEMINI_API_KEY` |
| `groq` | `GROQ_API_KEY` |
| `openrouter` | `OPENROUTER_API_KEY` |

Đổi `provider` trong `judge.yaml` là tự khắc chuyển sang biến tương ứng, không cần khai báo gì thêm.
Cấu hình mặc định hiện chỉ chạy một judge (`secondary: null`) nên chỉ cần `OPENAI_API_KEY`.
Bật judge thứ hai thì khai `secondary` với provider khác và cần thêm key của provider đó; ngược
lại, tắt tạm cho một lần chạy bằng `--no-second-judge` — đổi lại report mất phần đo độ tin cậy.

Chi phí judge được ghi vào cùng usage log với workflow (`logs/`, qua `DailyUsageLogger`), nhưng
`input_cost_per_1k`/`output_cost_per_1k` trong `config/llm.yaml` đang đặt theo giá gpt-4o-mini —
con số `cost_usd` của các lượt judge vì thế thấp hơn thực tế, đừng đọc thẳng.

Loader **từ chối** hai cấu hình:

- `primary.model` trùng model đã sinh ra thứ nó chấm. Judge chấm `clinical_events` của bước
  extraction, mà `config/llm.yaml` ghim bước đó ở `gpt-4o-mini` (SOAP hiện ghép deterministic
  nên phần văn bản không có LLM phía sau). Tự chấm output của chính mình đo self-preference
  nhiều ngang đo chất lượng, và sai lầm này vô hình trong kết quả — số chỉ đơn giản đẹp lên.
  Muốn làm cố ý thì đặt `allow_self_judge: true` và phải ghi rõ khi công bố.
- `secondary` trùng hệt `primary`: agreement giữa một model với chính nó đo nhiễu decoding,
  không phải độ tin cậy.

Gateway của judge **tắt fallback provider**: một report không nêu đúng model đã sinh ra nó
thì không audit được. Toàn bộ cấu hình được ghi vào report ở khoá `config`, và mỗi block
metric còn tự mang `judge: {provider, model}` của nó.

Override từng lần chạy mà không sửa file: `--judge-model`, `--judge-provider`,
`--second-judge-model`, `--second-judge-provider`, `--max-concurrency`, `--no-second-judge`,
hoặc trỏ sang file khác bằng `--config`. Override cũng đi qua đúng bộ validate trên.

Kappa < `min_reportable_kappa` (mặc định `0.6`) thì report tự đánh dấu `reportable: false` —
lúc đó số liệu chỉ để soi lỗi, không được trích như kết quả benchmark. Bỏ secondary judge
(`--no-second-judge`) thì rẻ hơn nhưng report không còn bằng chứng độ tin cậy nào.

## Cách tính điểm

Mẫu số chỉ tính những mục model thực sự trả lời; phần không trả lời tách ra thành
`judged_coverage` thay vì âm thầm gộp vào.

```
hallucination_rate       = (contradicted + unverifiable) / judged
contradicted_rate        = contradicted / judged        # transcript nói ngược lại
unverifiable_rate        = unverifiable / judged        # transcript không nhắc tới
unverified_evidence_rate = trích dẫn không có thật / (supported + contradicted)
critical_error_rate      = critical / predicted_facts   # cùng mẫu số với concept_fact precision
```

`unverified_evidence_rate` là chốt kiểm soát chính judge: mọi verdict `supported`/`contradicted`
phải trích **nguyên văn** transcript, và [judge.py](judge.py) đối chiếu lại trích dẫn đó bằng code.
Verdict dựa trên trích dẫn bịa bị đánh dấu `evidence_verified: false` và đếm riêng, không được
tính là có căn cứ. Tỷ lệ này cao nghĩa là chính judge đang bịa — vô hiệu cả run.

`critical_error_rate` dùng đúng tổng predicted fact mà `concept_fact` precision chia, để đọc
cạnh metric tất định mà không lặng lẽ đổi scope.

## Chạy

Tác vụ A chỉ cần predictions + transcript:

```powershell
python -m src.evaluation.runner --task hallucination `
  --predictions benchmarks\outputs\benchmark_soap_1\raw `
  --source benchmarks\SOAP-Benchmark-VN\aci-benchmark-vi `
  --judge-model gpt-4o `
  --output benchmarks\outputs\benchmark_soap_1\llm-judge.json
```

Tác vụ B cần thêm report fact-gold có `--include-cases`:

```powershell
python -m benchmarks.metrics.fact_gold `
  --gold benchmarks\SOAP-Benchmark-VN\fact-gold-vi `
  --predictions benchmarks\outputs\benchmark_soap_1\raw `
  --output benchmarks\outputs\benchmark_soap_1\fact-metrics.json `
  --include-cases --allow-partial-coverage

python -m src.evaluation.runner --task all `
  --predictions benchmarks\outputs\benchmark_soap_1\raw `
  --source benchmarks\SOAP-Benchmark-VN\aci-benchmark-vi `
  --gold benchmarks\SOAP-Benchmark-VN\fact-gold-vi `
  --fact-metrics benchmarks\outputs\benchmark_soap_1\fact-metrics.json `
  --include-records `
  --output benchmarks\outputs\benchmark_soap_1\llm-judge.json
```

## Nơi lưu report

Bỏ `--output` thì runner tự đặt chỗ file kế tiếp:

```
benchmarks/outputs/llm-judge_<model>_<lần chạy>.json
# ví dụ: benchmarks/outputs/llm-judge_gpt-4o_1.json
```

Số thứ tự đếm riêng cho từng model, và tên model nằm trong tên file vì report judge
chỉ so sánh được **trong cùng một judge** — hai file chỉ khác nhau ở số lần chạy nhưng
do hai model chấm sẽ mời gọi đúng phép so sánh không hợp lệ. File được `touch` ngay lúc
đặt chỗ nên hai run song song không giành cùng một số; việc đặt chỗ diễn ra **sau** khi
chấm xong, nên run hỏng giữa chừng không để lại file rỗng.

Muốn ghi chỗ khác thì vẫn truyền `--output` như cũ. Lưu ý `benchmarks/outputs/` đã nằm
trong `.gitignore`, nên report không vào git — cần giữ lại để đối chiếu về sau thì phải
chủ động copy ra ngoài.

## Calibrate trước khi tin số

Giống yêu cầu "bộ calibration được review độc lập" khi đổi `--fact-threshold` trong `METRICS.md`:
chạy `--include-records` trên một tập nhỏ và để người rà lại verdict trước khi công bố tỷ lệ trên
toàn bộ 112 ca. Bốn ca `D2N037-aci`, `D2N047-aci`, `D2N083-aci`, `D2N187-aci` là điểm khởi đầu tốt —
`fact-gold-vi/README.md` ghi nhận chúng có candidate không ground được về quote nguồn.

## Ghi chú kỹ thuật

- `artifacts.py` nhân bản thứ tự load prediction của `fact_gold` (chứ không import) vì
  `unmatched_prediction_indices` chỉ có nghĩa trên một danh sách event xếp giống hệt, và `src`
  không được phụ thuộc `benchmarks`.
- `event_statement()` ưu tiên `display_text` chứ không dùng `concept`: concept đã bị tước phủ định,
  mà judge thì không thể phát hiện lỗi polarity trong một câu đã bị xoá "không" trước khi model nhìn thấy.
