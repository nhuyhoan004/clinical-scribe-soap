# Dữ liệu ICD-10 Việt Nam

- `raw/icd10_vi.xlsx`: workbook Excel nguồn, được giữ nguyên nội dung.
- `processed/icd10_vi.jsonl`: dữ liệu mã ICD-10 có cấu trúc.
- `processed/icd10_vi.md`: tài liệu Markdown phục vụ semantic search và RAG.
- `processed/column_mapping.json`: mapping cột Excel sang trường chuẩn.
- `processed/validation_report.json`: báo cáo khảo sát và validation đầy đủ.
- `processed/validation_report.md`: bản tóm tắt validation.

Từ thư mục gốc của project, chạy:

```powershell
python -m src.icd10_data
```
