# Bộ transcript thử `REVIEW_PROFILE`

Dùng để đối chiếu hành vi của hai profile rà soát bản nháp trên cùng một hệ thống.
Toàn bộ là **dữ liệu giả lập** — xem [`../DATA_DISCLAIMER.md`](../DATA_DISCLAIMER.md).

Mỗi tệp dán thẳng vào **Bản ghi → Dán transcript**, rồi bấm **Sinh bản nháp**.

## Trước khi chạy

1. Vào **Hồ sơ & cài đặt → Mức rà soát bản nháp**, bật/tắt công tắc.
2. Profile được đóng dấu vào note **lúc sinh**. Đổi công tắc rồi thì phải **sinh
   bản nháp mới**; note cũ giữ nguyên cách hiển thị của profile đã tạo ra chúng.
3. Muốn so sánh hai profile, dùng **hai ca khám riêng** cho cùng một transcript —
   như vậy hai bản nháp nằm cạnh nhau, không đè lên nhau.

## Bảng kịch bản

| Tệp | Dựng để kiểm | `strict` | `minimal` |
|---|---|---|---|
| `CASE-A-day-du.txt` | Đường đi sạch, không thiếu gì | Bản nháp đủ 4 mục, checklist có `allergy` + `medication` | Bản nháp đủ 4 mục, **không có câu hỏi nào** |
| `CASE-B-thieu-chan-doan.txt` | Bác sĩ không nêu chẩn đoán | Mục A trống, checklist báo thiếu | Mục **A** hiện khối vàng hỏi chẩn đoán + hai nút |
| `CASE-C-thieu-chi-dinh.txt` | Bác sĩ không nêu kế hoạch | Mục P trống | Mục **P** hiện khối vàng hỏi chỉ định |
| `CASE-D-thieu-ca-hai.txt` | Không chẩn đoán, không kế hoạch | Cả A và P trống | **Cả A và P** cùng hiện câu hỏi |
| `CASE-E-benh-nhan-tu-chan-doan.txt` | Bệnh nhân tự chẩn đoán và tự đề xuất nội soi | Hai nội dung đó **biến mất** khỏi bản nháp | Chúng **ở lại** trong bản nháp kèm dấu ⚠ |
| `CASE-F-nhieu-diem-can-ra-soat.txt` | Nhiều điểm mơ hồ cùng lúc | Nhiều nội dung bị loại, mục S mỏng | Nhiều dòng ⚠, chip đếm ở đầu mục lên 2–4 |
| `CASE-G-noi-dung-dai.txt` | Ca đầy đủ và dài | Bản nháp dài, nhiều trích dẫn | Dùng để thử **thu gọn đầu mục**: bấm một dòng để mở bảng "Đối chiếu nguồn" và xem chip co lại |

## Vì sao có hai mức chắc chắn khác nhau

**Chắc chắn — B, C, D.** Quy tắc completeness chỉ hỏi khi *không có sự kiện nào
đã được chấp nhận* thuộc đúng loại. Bác sĩ không nói câu chẩn đoán nào thì không
có `condition` + `clinician_assessment` nào để thỏa mãn. Không phụ thuộc LLM.

**Rất có khả năng — E, F.** Chúng dựa vào `provenance_conflict`
([`grounding.py`](../../../src/extraction/grounding.py) — `_provenance_error`),
kích hoạt khi lượt nói của **bệnh nhân** sinh ra một `condition`, hoặc một
`investigation`/`care_action`/`medication` ở trạng thái `planned`. Đó là lý do
hai tệp này có câu bệnh nhân tự chẩn đoán và tự đề xuất xét nghiệm. Vẫn phụ thuộc
vào việc bộ trích xuất có thực sự tạo ra sự kiện từ lượt nói đó hay không, nên
kết quả có thể lệch giữa các lần chạy.

**Không dựng được bằng transcript.** `safety_qualifier_missing` cần một qualifier
liều/đường dùng **có tồn tại** nhưng ground hỏng — không nêu liều gì cả thì
`safety_quotes` rỗng và điều kiện không bao giờ đúng. `assertion_conflict` và
`temporality_conflict` cần bộ trích xuất gán nhãn sai so với dẫn chứng, tức là
cần nó mắc lỗi. Không có cách viết transcript nào ép được hai loại này.

## Kiểm chứng thực tế đã xảy ra gì

Nếu bản nháp `minimal` không hiện dấu ⚠ nào, đó vẫn là kết quả hợp lệ: lần trích
xuất đó không có sự kiện nào vào `needs_review`. Tra chính xác bằng:

```bash
docker compose exec postgres psql -U clinical -d clinical_notes -c "
SELECT nv.note_id,
       nv.content_snapshot ->> 'review_profile' AS profile,
       f ->> 'fact_id'      AS fact_id,
       f ->> 'review_status' AS review_status,
       f ->> 'review_issue_types' AS issue_types
FROM note_versions nv,
     jsonb_array_elements(nv.content_snapshot -> 'clinical_facts') f
WHERE nv.version_number = 1
ORDER BY nv.created_at DESC
LIMIT 40;"
```

Dòng nào có `review_status = warning_review` chính là dòng mang dấu ⚠ trên giao
diện, và `issue_types` là lý do hiện trong tooltip.
