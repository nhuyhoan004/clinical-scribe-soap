# Báo cáo kiểm tra chuyển đổi ICD-10 Việt Nam

- File nguồn: `data/icd10/raw/icd10_vi.xlsx`
- SHA-256: `245786ee429a711572636dc2392261f90e8fb5b9727a50d3164195710f281357`
- Sheet dữ liệu: `Bảng mã ICD10`
- Kích thước: A1:AC15848 (15848 dòng, 29 cột)
- Số bản ghi mã xuất ra: 15843

## Phân loại dòng

- `detailed_code`: 13753
- `heading_or_description`: 3
- `repeated_header`: 1
- `three_character_group`: 2090
- `unknown`: 1

## Kết quả validation

- Dòng không xác định: 1
- Mã không đúng cấu trúc: 1
- Mã trùng sau chuẩn hóa: 0
- Cờ không nhận diện: 3
- Sai khác với cột mã không dấu nguồn: 0
- Thiếu mã cha trực tiếp: 0

Chi tiết đầy đủ của mọi cảnh báo nằm trong `validation_report.json`.
