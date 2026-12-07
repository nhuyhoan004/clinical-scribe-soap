"""Test nguyên thuỷ mật khẩu/JWT — không cần CSDL."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from src.config import get_settings
from src.services.security import (
    ACCESS_TOKEN_TYPE,
    REFRESH_TOKEN_TYPE,
    InvalidTokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)


def test_password_hash_is_salted_and_verifiable():
    first = hash_password("mat-khau-rat-dai-2026")
    second = hash_password("mat-khau-rat-dai-2026")

    assert first != second  # muối khác nhau -> hai hash khác nhau
    assert verify_password("mat-khau-rat-dai-2026", first)
    assert not verify_password("mat-khau-rat-dai-2027", first)


def test_passwords_longer_than_72_bytes_are_not_truncated():
    # bcrypt thô chỉ đọc 72 byte đầu: hai mật khẩu dưới đây sẽ thành một nếu
    # không băm SHA-256 trước. Đây chính là lỗi mà `_bcrypt_payload` phòng.
    base = "x" * 72
    hashed = hash_password(base + "-duoi-A")

    assert verify_password(base + "-duoi-A", hashed)
    assert not verify_password(base + "-duoi-B", hashed)


def test_corrupted_hash_is_treated_as_wrong_password():
    assert not verify_password("bat-ky", "khong-phai-hash-bcrypt")


def test_access_token_round_trip():
    user_id = uuid.uuid4()
    token, expires_at = create_access_token(user_id, "clinician")
    claims = decode_token(token, ACCESS_TOKEN_TYPE)

    assert claims.user_id == user_id
    assert claims.role == "clinician"
    assert claims.token_type == ACCESS_TOKEN_TYPE
    assert abs((claims.expires_at - expires_at).total_seconds()) < 1


def test_refresh_token_carries_the_session_id_used_in_the_database():
    token, token_id, _ = create_refresh_token(uuid.uuid4(), "clinician")
    assert decode_token(token, REFRESH_TOKEN_TYPE).token_id == token_id


def test_refresh_token_is_rejected_where_an_access_token_is_required():
    # Nếu không kiểm `token_type`, refresh token (sống 7 ngày) sẽ gọi được API
    # thay access token, và thu hồi phiên trở thành vô nghĩa.
    token, _, _ = create_refresh_token(uuid.uuid4(), "clinician")
    with pytest.raises(InvalidTokenError):
        decode_token(token, ACCESS_TOKEN_TYPE)


def test_expired_token_is_rejected():
    issued_at = datetime.now(UTC) - timedelta(days=1)
    token, _ = create_access_token(uuid.uuid4(), "clinician", issued_at=issued_at)
    with pytest.raises(InvalidTokenError):
        decode_token(token, ACCESS_TOKEN_TYPE)


def test_token_signed_with_another_secret_is_rejected():
    settings = get_settings()
    forged = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "role": "admin",
            "token_type": ACCESS_TOKEN_TYPE,
            "jti": str(uuid.uuid4()),
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
        },
        "attacker-secret-key-at-least-32-bytes-long",
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(InvalidTokenError):
        decode_token(forged, ACCESS_TOKEN_TYPE)


def test_unsigned_alg_none_token_is_rejected():
    # jwt.decode có algorithms=[HS256] nên "alg": "none" không lọt — kiểm lại
    # bằng test vì đây là lỗ hổng JWT kinh điển nhất.
    forged = jwt.encode({"sub": str(uuid.uuid4()), "token_type": ACCESS_TOKEN_TYPE}, key="", algorithm="none")
    with pytest.raises(InvalidTokenError):
        decode_token(forged, ACCESS_TOKEN_TYPE)


def test_refresh_token_hash_is_stable_and_not_the_token_itself():
    token, _, _ = create_refresh_token(uuid.uuid4(), "clinician")
    digest = hash_refresh_token(token)

    assert digest == hash_refresh_token(token)
    assert digest != token
    assert len(digest) == 64
