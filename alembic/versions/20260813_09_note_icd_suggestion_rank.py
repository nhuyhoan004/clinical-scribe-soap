"""Thứ hạng lâm sàng của từng mã ICD gợi ý.

Revision ID: 20260813_09
Revises: 20260812_08
Create Date: 2026-08-13

VÌ SAO CẦN CỘT NÀY, KHÔNG SẮP LẠI THEO `confidence` ĐƯỢC:

`confidence` là điểm RRF của bộ tra (lexical + dense hợp nhất). Sau khi thêm bước
LLM xếp lại (`src/icd/rerank.py`), điểm đó KHÔNG còn là tín hiệu xếp hạng nữa —
LLM đổi thứ tự mà không đổi điểm. Đo trên ca viêm phổi trong dữ liệu demo:

    hạng 1  J18.1  viêm phổi thùy              confidence 0.02942
    hạng 2  J67.8  viêm phổi quá mẫn do bụi    confidence 0.03126
    hạng 3  C34.3  U ÁC TÍNH thùy dưới phổi    confidence 0.02944

Đường đọc sắp theo `confidence DESC` nên giao diện hiện J67.8 rồi **C34.3 (ung thư
phổi)** lên trên J18.1 — đúng thứ tự mà bước xếp lại vừa sửa xong. Với một ca viêm
phổi thì đó không phải chuyện thẩm mỹ.

Thứ hạng là dữ liệu do bước xếp lại quyết định; nó phải được lưu chứ không suy lại
được từ điểm số. Trước đây nó chỉ nằm trong câu chữ `rationale` ("Truy xuất hạng
2 cho..."), tức là ở chỗ không truy vấn được.

`nullable=True`: các dòng đã có trong CSDL không biết hạng của mình. Đường đọc xếp
`NULLS LAST` rồi mới tới `confidence`, nên dữ liệu cũ vẫn hiện đúng như trước.
"""

import sqlalchemy as sa

from alembic import op

revision = "20260813_09"
down_revision = "20260812_08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("note_icd_suggestions", sa.Column("rank", sa.Integer(), nullable=True))
    op.create_check_constraint("rank_positive", "note_icd_suggestions", "rank IS NULL OR rank >= 1")


def downgrade() -> None:
    op.drop_constraint("rank_positive", "note_icd_suggestions", type_="check")
    op.drop_column("note_icd_suggestions", "rank")
