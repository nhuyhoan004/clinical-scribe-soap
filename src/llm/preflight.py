"""Kiểm tra cấu hình LLM một lần lúc khởi động và in kết quả ra log.

Vì sao cần: khoá LLM sai chỉ lộ ra khi bác sĩ bấm "Sinh bản nháp", và lúc đó nó
hiện thành lỗi ở chỗ khác hẳn. Đã mất thời gian thật vì chuyện này trên bản demo
qua Cloudflare Tunnel: container backend cũ hơn `docker-compose.override.yml` nên
`LLM_CONFIG_PATH` vẫn trỏ vào `config/llm.yaml` (provider `openai`) trong khi khoá
OpenAI trong `.env` chỉ là placeholder `sk-your-key-here`. Máy chủ khởi động bình
thường, `/health` xanh, mọi thứ trông ổn — cho tới lượt gọi LLM đầu tiên.

Một dòng log lúc khởi động là đủ để thấy ngay:

    LLM: provider=gemini model=gemini-2.5-flash config=/app/config/llm.local.yaml — GỌI ĐƯỢC

Chỉ ĐỌC và BÁO, không chặn khởi động: máy chủ vẫn phải phục vụ đăng nhập, danh
sách ca khám và xem bản ghi khi trợ lý AI đang chết.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

from pydantic import BaseModel


def _say(message: str) -> None:
    # `print` chứ không `logging`: dự án chưa cấu hình logging, xem src/icd/warmup.py.
    print(message, flush=True)


class _Ping(BaseModel):
    ok: str


async def check_llm_configuration() -> bool:
    """Gọi thử LLM một lần. Trả về True nếu gọi được. Không bao giờ raise."""
    try:
        from src.llm.gateway import LLMGateway

        gateway = LLMGateway()
        provider = type(gateway.provider).__name__
        settings = gateway.settings
        config_path = os.getenv("LLM_CONFIG_PATH", "(mặc định)")
    except Exception as error:
        _say(f"LLM: KHÔNG DỰNG ĐƯỢC gateway — {type(error).__name__}: {error}")
        return False

    configured_base = str(getattr(gateway.provider, "base_url", None) or settings.openai_base_url).strip()
    custom_openai = bool(configured_base) and (urlparse(configured_base).hostname or "").casefold() != "api.openai.com"
    if provider != "OpenAIProvider" or custom_openai:
        _say(
            "LLM PHI WARNING: clinical data uses a non-official OpenAI endpoint/provider; "
            "verify retention, access, and data-processing terms."
        )

    try:
        await gateway.structured('Trả về JSON {"ok": "ok"}', _Ping)
    except Exception as error:
        # Cắt ngắn: thông điệp lỗi của provider có thể mang theo mẩu khoá API, mà
        # đây là log máy chủ chứ không phải phản hồi cho client — vẫn không nên
        # rải khoá dài dòng ra file log.
        _say(f"LLM: provider={provider} config={config_path} — KHÔNG GỌI ĐƯỢC")
        _say(f"     {type(error).__name__}")
        _say("     Sinh SOAP và trợ lý ghi chú sẽ trả 503 cho tới khi sửa xong.")
        return False

    _say(f"LLM: provider={provider} config={config_path} — GỌI ĐƯỢC")
    return True
