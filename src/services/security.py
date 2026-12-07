"""Nguyên thuỷ mật khẩu và JWT cho BL-004.

Tầng này cố tình *không* biết gì về CSDL hay FastAPI: nó chỉ băm mật khẩu và
ký/giải mã token. Nhờ vậy nó test được không cần Postgres, và luật nghiệp vụ
(khoá đăng nhập, xoay vòng token) nằm gọn ở `src/services/auth.py`.
"""

import base64
import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from src.config import get_settings

ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"


class InvalidTokenError(Exception):
    """Token sai chữ ký, hết hạn, thiếu claim, hoặc dùng sai loại."""


@dataclass(frozen=True)
class TokenClaims:
    user_id: uuid.UUID
    role: str
    token_type: str
    token_id: uuid.UUID
    expires_at: datetime


def _bcrypt_payload(password: str) -> bytes:
    """Ép mật khẩu về 44 byte trước khi đưa cho bcrypt.

    bcrypt chỉ đọc 72 byte đầu. Không xử lý thì hai mật khẩu dài khác nhau ở
    ký tự thứ 73 trở đi sẽ là *cùng một* mật khẩu — âm thầm, không báo lỗi.
    Băm SHA-256 rồi base64 (đây cũng là cách của passlib `bcrypt_sha256`) giữ
    được toàn bộ mật khẩu và luôn vừa giới hạn.
    """
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_bcrypt_payload(password), bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(_bcrypt_payload(password), hashed_password.encode("ascii"))
    except ValueError:
        # Hash trong DB hỏng/không đúng định dạng bcrypt -> coi như sai mật
        # khẩu, không để 500 làm lộ ra rằng tài khoản này có tồn tại.
        return False


# Băm sẵn một mật khẩu ngẫu nhiên để so khi email không tồn tại. Bỏ qua bước
# này thì "email không tồn tại" trả lời nhanh hơn "sai mật khẩu" vài chục ms —
# đủ để dò xem ai có tài khoản trong hệ thống.
_DUMMY_PASSWORD_HASH = hash_password(uuid.uuid4().hex)


def waste_password_verification_time() -> None:
    verify_password("wrong-password", _DUMMY_PASSWORD_HASH)


def hash_refresh_token(token: str) -> str:
    """Khoá tra cứu phiên trong DB. Xem docstring của `RefreshToken`."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _encode(
    user_id: uuid.UUID, role: str, token_type: str, lifetime: timedelta, issued_at: datetime
) -> tuple[str, uuid.UUID, datetime]:
    settings = get_settings()
    token_id = uuid.uuid4()
    expires_at = issued_at + lifetime
    payload = {
        "sub": str(user_id),
        "role": role,
        "token_type": token_type,
        "jti": str(token_id),
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, token_id, expires_at


def create_access_token(user_id: uuid.UUID, role: str, issued_at: datetime | None = None) -> tuple[str, datetime]:
    settings = get_settings()
    issued_at = issued_at or datetime.now(UTC)
    token, _, expires_at = _encode(
        user_id, role, ACCESS_TOKEN_TYPE, timedelta(minutes=settings.access_token_ttl_minutes), issued_at
    )
    return token, expires_at


def create_refresh_token(
    user_id: uuid.UUID, role: str, issued_at: datetime | None = None
) -> tuple[str, uuid.UUID, datetime]:
    settings = get_settings()
    issued_at = issued_at or datetime.now(UTC)
    return _encode(user_id, role, REFRESH_TOKEN_TYPE, timedelta(days=settings.refresh_token_ttl_days), issued_at)


def decode_token(token: str, expected_type: str) -> TokenClaims:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub", "jti"]},
        )
    except jwt.PyJWTError as error:
        raise InvalidTokenError(str(error)) from error

    # Không kiểm `token_type` thì refresh token (sống 7 ngày) dùng thay access
    # token được — thu hồi phiên xong vẫn gọi API tiếp được cả tuần.
    if payload.get("token_type") != expected_type:
        raise InvalidTokenError(f"expected a {expected_type} token")

    try:
        return TokenClaims(
            user_id=uuid.UUID(payload["sub"]),
            role=payload.get("role", ""),
            token_type=payload["token_type"],
            token_id=uuid.UUID(payload["jti"]),
            expires_at=datetime.fromtimestamp(payload["exp"], tz=UTC),
        )
    except (KeyError, ValueError) as error:
        raise InvalidTokenError(f"malformed claims: {error}") from error
