"""Hàng rào access token ở ngoài rìa API (BL-004).

Vì sao cần, khi đã có dependency `get_current_user` trên từng route: dependency
chỉ bảo vệ những route *có khai báo nó*. Thêm một route mới mà quên khai báo là
một endpoint lâm sàng mở toang, và không có gì báo lỗi. Middleware đảo chiều
mặc định: mọi thứ dưới `/api/v1` đóng, muốn mở phải ghi tên vào danh sách công
khai ngay dưới đây — một dòng diff mà người review nhìn thấy.

Middleware chỉ kiểm chữ ký + hạn của token (không chạm DB, chạy trên mọi
request). Quyền theo vai và theo chủ sở hữu dữ liệu nằm ở `src/api/deps.py`.
"""

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from src.services.security import ACCESS_TOKEN_TYPE, InvalidTokenError, decode_token

PROTECTED_PREFIX = "/api/v1"

# Chỉ những đường dẫn ở đây được gọi khi chưa đăng nhập.
PUBLIC_API_PATHS = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/status",
    }
)


class AccessTokenPerimeterMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path.rstrip("/") or "/"
        is_protected = path.startswith(PROTECTED_PREFIX) and path not in PUBLIC_API_PATHS

        # Preflight CORS không mang được header Authorization theo chuẩn fetch;
        # chặn nó ở đây là chặn luôn mọi lời gọi từ trình duyệt.
        if not is_protected or request.method == "OPTIONS":
            return await call_next(request)

        header = request.headers.get("Authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return _unauthorized("Thiếu access token")

        try:
            request.state.token_claims = decode_token(token, ACCESS_TOKEN_TYPE)
        except InvalidTokenError as error:
            # 401 (không phải 403) là tín hiệu để frontend tự gọi /auth/refresh
            # rồi thử lại — xem `frontend/index.html`.
            return _unauthorized(f"Access token không hợp lệ: {error}")

        return await call_next(request)


def _unauthorized(detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": detail},
        headers={"WWW-Authenticate": "Bearer"},
    )
