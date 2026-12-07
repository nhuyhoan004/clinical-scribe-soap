# Hướng dẫn SOAP template

Mỗi file JSON trong thư mục này là một template chuyên khoa độc lập. Registry chuẩn tại
`src/soap/template.py` tự quét các file `*.json` ngay trong thư mục; module
`src/services/soap_templates.py` chỉ giữ các tên import tương thích.

## Thêm template

1. Sao chép một file hiện có và đặt tên mới.
2. Đổi `template_id`, `display_name`, `version`, `use_when` và nội dung chuyên khoa.
3. Giữ đúng thứ tự `subjective`, `objective`, `assessment`, `plan` trong `sections` và trong
   `output` của mỗi few-shot.
4. Mỗi section phải có `title`, `category_order`, `required_fields`, `instructions`; toàn bộ
   `category_order` phải ánh xạ đủ mỗi `FactCategory` đúng một lần.
5. `few_shot_examples` phải có ít nhất một cặp input/output. Mọi chẩn đoán trong Assessment và
   mọi hành động trong Plan phải được bác sĩ nêu rõ trong input; không thêm thuốc, tư vấn hoặc
   nhãn dữ liệu thiếu ngoài nguồn.
6. Trường không có fact nguồn phải được bỏ qua theo `empty_policy: omit`.
7. Chạy `pytest tests/test_services/test_soap_templates.py tests/test_soap/test_render_template.py -v`
   và `make check`.

## Few-shot dùng chung

- Các ví dụ ACI được duyệt nằm trực tiếp trong `templates/soap/fewshots/*.json`; loader không quét
  thư mục con.
- Mỗi file dùng cùng hợp đồng `example_id`, `input`, `output` như ví dụ nhúng trong template và
  bổ sung `metadata` để lưu nguồn, split, giấy phép và checksum.
- Chỉ `train` và `valid` được phép xuất hiện. Không đưa benchmark test vào catalog hoặc prompt.
- `input` là transcript ví dụ, không phải transcript của ca hiện tại. Ca hiện tại luôn đi qua
  Normalize → Extractor → ClinicalFact; các fact đã grounded mới được dùng để dựng SOAP skeleton.
- Few-shot chỉ minh họa cách trình bày. Output chứa chẩn đoán, thuốc, liều, số đo hoặc kế hoạch
  không có trong facts của ca hiện tại sẽ bị từ chối và chuyển sang deterministic fallback.
- Chạy thêm `pytest tests/test_soap/test_retrieval.py tests/test_soap/test_hybrid_composer.py -v` khi
  sửa catalog hoặc retrieval.

Không phải là dữ liệu bệnh nhân thật. Ví dụ hoàn toàn hư cấu và note do agent tạo luôn là bản
nháp chờ nhân viên y tế rà soát.

## Nguồn cấu trúc SOAP

- NCBI Bookshelf, *SOAP Notes*: <https://www.ncbi.nlm.nih.gov/books/NBK482263/>
- CMS, *Your Medical Documentation Matters — Case Study Guide*:
  <https://www.cms.gov/sites/default/files/2019-11/docmatters-casestudy-guide.pdf>
- AAFP, *Reduce malpractice risk with a SOOOAAP note*:
  <https://www.aafp.org/fpm/blogs/quick-tips/documentation_tips>

Các nguồn trên định hướng cấu trúc ghi chép; chúng không phải phác đồ chẩn đoán hoặc điều trị.
