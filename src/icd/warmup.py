"""Hâm nóng đường tra mã ICD ngay khi API khởi động.

Lời tra ICD ĐẦU TIÊN của một tiến trình mất khoảng 77 giây, các lời sau chỉ mất
0,1-0,15 giây. Chênh lệch đó không phải do truy vấn: nó là tiền nạp một lần cho
cả tiến trình — nạp model sentence-transformers, đọc tệp embedding đã dựng sẵn từ
đĩa, và dựng bản ghi danh mục. Cả ba đều được giữ lại trong tiến trình sau lần
đầu (xem `TransformerDenseRetriever._embeddings` và `ICDCatalogIndex._records_cache`).

Không hâm nóng thì toàn bộ 77 giây đó rơi vào lần bác sĩ bấm "Sinh bản nháp" đầu
tiên sau mỗi lần khởi động lại backend — đúng lúc không nên chờ nhất. Trả tiền
trước lúc khởi động thì người dùng không phải trả.

Chạy trong luồng riêng và bọc kín lỗi: hâm nóng thất bại chỉ có nghĩa là lời tra
đầu tiên lại chậm, không được phép làm API không khởi động được.
"""

from __future__ import annotations

import time
import traceback


# `print` chứ không phải `logging`: dự án chưa cấu hình logging ở đâu cả, nên
# `logger.info` dưới uvicorn không có handler nào nhận và biến mất — mà thông báo
# này phải nhìn thấy được trong `docker compose logs` (README dặn grep nó để biết
# đã hâm nóng xong chưa). `flush` vì stdout trong container bị đệm theo khối.
def _say(message: str) -> None:
    print(message, flush=True)


# Truy vấn mồi. Nội dung không quan trọng — cần một lời tra thật đi hết đường để
# model và embedding được nạp; kết quả bị bỏ.
_WARMUP_QUERY = "viêm phổi"


def warm_icd_retrieval() -> None:
    """Nạp sẵn danh mục ICD, model dense và embedding. Không bao giờ raise."""
    started = time.monotonic()
    try:
        from src.icd.dense import get_default_dense_retriever
        from src.icd.index import ICDCatalogIndex

        index = ICDCatalogIndex.ensure()
        index.records()
        get_default_dense_retriever().retrieve(index, _WARMUP_QUERY, 5)
    except Exception:
        _say("Hâm nóng đường tra ICD thất bại; lời tra đầu tiên sẽ chậm:")
        # In nguyên traceback: đây là log khởi động của máy chủ, không phải phản
        # hồi cho client, nên đường dẫn cache và tên model ở đây là thứ cần thiết
        # để sửa. Không có PHI nào đi qua chỗ này — truy vấn mồi là hằng số.
        traceback.print_exc()
        return
    _say(f"Đã hâm nóng đường tra ICD trong {time.monotonic() - started:.1f}s")
