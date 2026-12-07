"""Acceptance criteria của BL-004 — đăng nhập, khoá tạm, xoay vòng token.

Chạy trên Postgres thật (xem `tests/conftest.py`): bộ đếm đăng nhập sai sống
trong CSDL, nên test bằng mock sẽ không chứng minh được điều gì.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from src.config import get_settings
from src.models.database import RefreshToken, User, UserRole
from src.services.security import create_access_token

PASSWORD = "mat-khau-rat-dai-2026"


@pytest.mark.asyncio
async def test_login_returns_an_access_and_refresh_token(api, user_factory):
    user = user_factory()

    response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == get_settings().access_token_ttl_minutes * 60
    assert body["access_token"] and body["refresh_token"]


@pytest.mark.asyncio
async def test_login_accepts_email_in_any_letter_case(api, user_factory):
    user = user_factory()

    response = await api.post("/api/v1/auth/login", json={"email": user.email.upper(), "password": PASSWORD})

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_wrong_password_returns_401_without_revealing_the_account(api, user_factory):
    user = user_factory()

    wrong = await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai-mat-khau"})
    unknown = await api.post("/api/v1/auth/login", json={"email": "khong-ton-tai@clinic.example", "password": "x"})

    assert wrong.status_code == unknown.status_code == 401
    # Cùng một thông điệp -> không dò được email nào có tài khoản.
    assert wrong.json()["detail"] == unknown.json()["detail"]


# ---- AC 1: sai 5 lần -> khoá tạm 5 phút -------------------------------------


@pytest.mark.asyncio
async def test_five_wrong_passwords_lock_the_account_for_five_minutes(api, user_factory, db_session):
    user = user_factory()
    settings = get_settings()

    for attempt in range(1, settings.login_max_failed_attempts):
        response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai"})
        assert response.status_code == 401, f"lần sai thứ {attempt} phải là 401"

    locking = await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai"})

    assert locking.status_code == 423
    retry_after = int(locking.headers["Retry-After"])
    assert 0 < retry_after <= settings.login_lockout_minutes * 60

    db_session.expire_all()
    locked_user = db_session.get(User, user.id)
    assert locked_user.locked_until is not None
    remaining = locked_user.locked_until - datetime.now(UTC)
    assert timedelta(minutes=4) < remaining <= timedelta(minutes=5)


@pytest.mark.asyncio
async def test_correct_password_is_refused_while_the_account_is_locked(api, user_factory):
    user = user_factory()
    for _ in range(get_settings().login_max_failed_attempts):
        await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai"})

    response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})

    # Đây là điểm mấu chốt: khoá phải chặn cả mật khẩu ĐÚNG, nếu không thì
    # người dò chỉ cần đoán trúng ở lần thứ 6 là vào được.
    assert response.status_code == 423


@pytest.mark.asyncio
async def test_login_works_again_once_the_lockout_window_passes(api, user_factory, db_session):
    user = user_factory()
    for _ in range(get_settings().login_max_failed_attempts):
        await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai"})

    # Tua thời gian bằng cách kéo lùi mốc hết khoá, thay vì chờ thật 5 phút.
    db_session.get(User, user.id).locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})

    assert response.status_code == 200
    db_session.expire_all()
    unlocked = db_session.get(User, user.id)
    assert unlocked.locked_until is None
    assert unlocked.failed_login_count == 0
    assert unlocked.last_login_at is not None


@pytest.mark.asyncio
async def test_a_successful_login_clears_earlier_failures(api, user_factory, db_session):
    user = user_factory()
    for _ in range(get_settings().login_max_failed_attempts - 1):
        await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai"})

    await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})
    db_session.expire_all()
    assert db_session.get(User, user.id).failed_login_count == 0

    # 4 lần sai cũ đã được xoá -> lần sai tiếp theo mới là lần thứ nhất.
    response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": "sai"})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_inactive_account_cannot_log_in(api, user_factory):
    user = user_factory(is_active=False)

    response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})

    assert response.status_code == 403


# ---- AC 2: token hết hạn thì FE tự refresh, không văng ra login -------------


@pytest.mark.asyncio
async def test_protected_route_needs_a_token(api):
    response = await api.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_expired_access_token_can_be_renewed_without_logging_in_again(api, user_factory):
    """Đúng kịch bản mà frontend chạy khi bác sĩ đang soạn note dở."""
    user = user_factory()
    tokens = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()

    expired_token, _ = create_access_token(user.id, user.role, issued_at=datetime.now(UTC) - timedelta(days=1))
    rejected = await api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert rejected.status_code == 401  # tín hiệu để FE gọi /auth/refresh

    refreshed = await api.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200

    retried = await api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"})
    assert retried.status_code == 200
    assert retried.json()["email"] == user.email


@pytest.mark.asyncio
async def test_refresh_rotates_the_session_and_kills_the_old_token(api, user_factory):
    user = user_factory()
    first = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()

    second = await api.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert second.status_code == 200
    assert second.json()["refresh_token"] != first["refresh_token"]

    reused = await api.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert reused.status_code == 401


@pytest.mark.asyncio
async def test_reusing_a_rotated_token_revokes_every_session_of_that_user(api, user_factory, db_session):
    user = user_factory()
    first = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()
    second = (await api.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})).json()

    # Token cũ quay lại = có hai bên cùng giữ nó. Không biết bên nào là bác sĩ
    # thật, nên cắt hết phiên chứ không im lặng cấp tiếp.
    await api.post("/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})

    still_valid = await api.post("/api/v1/auth/refresh", json={"refresh_token": second["refresh_token"]})
    assert still_valid.status_code == 401

    db_session.expire_all()
    sessions = db_session.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)).all()
    assert sessions and all(session.revoked_at is not None for session in sessions)


@pytest.mark.asyncio
async def test_refresh_token_cannot_be_used_as_an_access_token(api, user_factory):
    user = user_factory()
    tokens = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()

    response = await api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"})

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_only_the_session_it_was_given(api, user_factory):
    user = user_factory()
    phone = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()
    desktop = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()

    assert (await api.post("/api/v1/auth/logout", json={"refresh_token": phone["refresh_token"]})).status_code == 204

    assert (await api.post("/api/v1/auth/refresh", json={"refresh_token": phone["refresh_token"]})).status_code == 401
    assert (await api.post("/api/v1/auth/refresh", json={"refresh_token": desktop["refresh_token"]})).status_code == 200


@pytest.mark.asyncio
async def test_logout_is_idempotent(api, user_factory):
    user = user_factory()
    tokens = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()

    first = await api.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    second = await api.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})

    assert first.status_code == second.status_code == 204


@pytest.mark.asyncio
async def test_deactivating_an_account_stops_it_from_refreshing(api, user_factory, db_session):
    user = user_factory()
    tokens = (await api.post("/api/v1/auth/login", json={"email": user.email, "password": PASSWORD})).json()

    db_session.get(User, user.id).is_active = False
    db_session.commit()

    response = await api.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_access_token_of_a_deactivated_account_is_refused(api, user_factory, db_session, auth_headers):
    user = user_factory()
    headers = await auth_headers(user)

    db_session.get(User, user.id).is_active = False
    db_session.commit()

    # Access token vẫn còn hạn và chữ ký vẫn đúng; chỉ lần tra DB trong
    # get_current_user mới chặn được.
    assert (await api.get("/api/v1/auth/me", headers=headers)).status_code == 403


# ---- Phân quyền theo vai -----------------------------------------------------


@pytest.mark.asyncio
async def test_only_admin_can_create_accounts(api, user_factory, auth_headers):
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    payload = {
        # Email sinh ngẫu nhiên: DB dev có sẵn tài khoản demo, test không được
        # phụ thuộc vào việc DB rỗng.
        "email": f"bs-{uuid.uuid4().hex}@clinic.example",
        "display_name": "BS. Mới",
        "password": "mat-khau-du-dai-2026",
    }

    refused = await api.post("/api/v1/auth/users", json=payload, headers=await auth_headers(clinician))
    assert refused.status_code == 403

    created = await api.post("/api/v1/auth/users", json=payload, headers=await auth_headers(admin))
    assert created.status_code == 201
    assert created.json()["role"] == "clinician"

    duplicate = await api.post("/api/v1/auth/users", json=payload, headers=await auth_headers(admin))
    assert duplicate.status_code == 409


@pytest.mark.asyncio
async def test_new_account_can_log_in_with_the_password_it_was_created_with(api, user_factory, auth_headers):
    admin = user_factory(role=UserRole.ADMIN)
    email = f"bs-{uuid.uuid4().hex}@clinic.example"
    await api.post(
        "/api/v1/auth/users",
        json={"email": email, "display_name": "BS. Hai", "password": "mat-khau-du-dai-2026"},
        headers=await auth_headers(admin),
    )

    response = await api.post("/api/v1/auth/login", json={"email": email, "password": "mat-khau-du-dai-2026"})

    assert response.status_code == 200
