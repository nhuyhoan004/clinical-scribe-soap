"""Luật nghiệp vụ đăng nhập cho BL-004: khoá tạm, cấp và xoay vòng token.

Tầng route (`src/api/auth.py`) chỉ dịch các exception ở đây thành mã HTTP —
mọi quyết định "cho vào hay không" nằm trong file này để test được thẳng bằng
một `Session`, không cần đi qua HTTP.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from src.config import get_settings
from src.models.database import AuditAction, RefreshToken, User
from src.services.audit import append_audit_log
from src.services.security import (
    REFRESH_TOKEN_TYPE,
    InvalidTokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_refresh_token,
    verify_password,
    waste_password_verification_time,
)


class AuthError(Exception):
    """Gốc của mọi lý do từ chối đăng nhập."""


class InvalidCredentialsError(AuthError):
    """Sai email hoặc mật khẩu. Cố tình không phân biệt hai trường hợp."""


class AccountLockedError(AuthError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("account temporarily locked")
        self.retry_after_seconds = retry_after_seconds


class InactiveAccountError(AuthError):
    """Tài khoản bị vô hiệu hoá — mật khẩu đúng cũng không vào được."""


class InvalidRefreshTokenError(AuthError):
    """Refresh token sai, hết hạn, đã bị thu hồi, hoặc đang bị dùng lại."""


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str = "bearer"


def _record_auth_event(
    session: Session,
    action: AuditAction,
    user_id: uuid.UUID,
    ip_address: str,
    now: datetime,
) -> None:
    """Ghi một sự kiện xác thực vào `audit_logs`.

    KHÔNG ghi email, mật khẩu hay số lần sai vào đây: bảng này admin đọc được
    (docs/architecture/database_guide.md mục 5) và chỉ nhận đúng các cột đã
    khai báo, không còn chỗ nhét JSON tự do. Con trỏ tới người dùng là đủ để
    một vụ dò mật khẩu không trôi qua mà không để lại dấu vết nào.
    """
    append_audit_log(
        session,
        actor_user_id=user_id,
        action=action,
        target_type="user",
        target_id=user_id,
        ip_address=ip_address,
        now=now,
    )


def _find_user_by_email(session: Session, email: str) -> User | None:
    # So sánh không phân biệt hoa thường: bác sĩ gõ "BS.Minh@..." lúc đăng ký
    # và "bs.minh@..." lúc đăng nhập vẫn phải là một người.
    return session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))


def _register_failed_attempt(session: Session, user: User, now: datetime, ip_address: str) -> datetime | None:
    """Tăng bộ đếm sai; trả về thời điểm hết khoá nếu lần này chạm ngưỡng.

    Cộng dồn bằng một câu UPDATE trên giá trị của CSDL (không phải giá trị đã
    đọc vào Python) để nhiều request sai mật khẩu chạy song song không ghi đè
    lẫn nhau — nếu không, gửi 5 request cùng lúc sẽ chỉ đếm thành 1.
    """
    settings = get_settings()
    counted = session.scalar(
        update(User)
        .where(User.id == user.id)
        .values(failed_login_count=User.failed_login_count + 1)
        .returning(User.failed_login_count)
        .execution_options(synchronize_session=False)
    )

    locked_until: datetime | None = None
    if counted is not None and counted >= settings.login_max_failed_attempts:
        locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
        # Đặt lại bộ đếm về 0 cùng lúc với khi khoá: hết 5 phút là bác sĩ có
        # lại đủ 5 lượt thử, không phải bị khoá ngay ở lần sai kế tiếp.
        session.execute(update(User).where(User.id == user.id).values(failed_login_count=0, locked_until=locked_until))
        _record_auth_event(session, AuditAction.LOGIN_LOCKED, user.id, ip_address, now)
    else:
        _record_auth_event(session, AuditAction.LOGIN_FAILED, user.id, ip_address, now)

    session.commit()
    return locked_until


def authenticate(
    session: Session,
    email: str,
    password: str,
    now: datetime | None = None,
    ip_address: str = "unknown",
) -> User:
    now = now or datetime.now(UTC)
    user = _find_user_by_email(session, email)

    if user is None:
        # Vẫn tiêu tốn đúng chừng ấy thời gian như một lần thử mật khẩu thật,
        # để không đo được từ bên ngoài rằng email nào có tài khoản.
        waste_password_verification_time()
        raise InvalidCredentialsError

    if user.locked_until is not None and user.locked_until > now:
        raise AccountLockedError(_seconds_until(user.locked_until, now))

    if not verify_password(password, user.hashed_password):
        locked_until = _register_failed_attempt(session, user, now, ip_address)
        if locked_until is not None:
            raise AccountLockedError(_seconds_until(locked_until, now))
        raise InvalidCredentialsError

    if not user.is_active:
        raise InactiveAccountError

    session.execute(
        update(User).where(User.id == user.id).values(failed_login_count=0, locked_until=None, last_login_at=now)
    )
    _record_auth_event(session, AuditAction.LOGIN_SUCCEEDED, user.id, ip_address, now)
    session.commit()
    session.refresh(user)
    return user


def _seconds_until(moment: datetime, now: datetime) -> int:
    return max(1, int((moment - now).total_seconds()))


def _issue_token_pair(session: Session, user: User, now: datetime) -> tuple[TokenPair, uuid.UUID]:
    """Cấp cặp token và ghi phiên — KHÔNG commit, để hàm gọi gộp transaction."""
    access_token, access_expires_at = create_access_token(user.id, user.role, issued_at=now)
    refresh_token, refresh_token_id, refresh_expires_at = create_refresh_token(user.id, user.role, issued_at=now)

    session.add(
        RefreshToken(
            id=refresh_token_id,
            user_id=user.id,
            token_hash=hash_refresh_token(refresh_token),
            expires_at=refresh_expires_at,
        )
    )
    # Đẩy INSERT xuống DB ngay. Người gọi (`rotate_refresh_token`) sẽ gán
    # `replaced_by_token_id` trỏ tới dòng này; nếu để unit-of-work tự xếp thứ
    # tự lúc commit, nó phát UPDATE trước INSERT và Postgres từ chối vì khoá
    # ngoại tự trỏ chưa có đích.
    session.flush()
    _prune_expired_tokens(session, user.id, now)

    pair = TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=int((access_expires_at - now).total_seconds()),
    )
    return pair, refresh_token_id


def issue_token_pair(session: Session, user: User, now: datetime | None = None) -> TokenPair:
    now = now or datetime.now(UTC)
    pair, _ = _issue_token_pair(session, user, now)
    session.commit()
    return pair


def _prune_expired_tokens(session: Session, user_id: uuid.UUID, now: datetime) -> None:
    """Xoá phiên đã hết hạn của chính người dùng này mỗi lần họ lấy token mới.

    Không cần cron: phiên hết hạn không còn giá trị bảo mật, và mỗi người dùng
    tự dọn phần của mình thì bảng không phình theo thời gian.
    """
    expired = session.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.expires_at < now)
    ).all()
    for token in expired:
        session.delete(token)


def login(
    session: Session,
    email: str,
    password: str,
    now: datetime | None = None,
    ip_address: str = "unknown",
) -> tuple[User, TokenPair]:
    now = now or datetime.now(UTC)
    user = authenticate(session, email, password, now=now, ip_address=ip_address)
    return user, issue_token_pair(session, user, now=now)


def _load_session_record(session: Session, refresh_token: str) -> RefreshToken:
    try:
        decode_token(refresh_token, REFRESH_TOKEN_TYPE)
    except InvalidTokenError as error:
        raise InvalidRefreshTokenError(str(error)) from error

    record = session.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(refresh_token)))
    if record is None:
        # Chữ ký hợp lệ nhưng không có phiên: token của một secret cũ, hoặc
        # phiên đã bị dọn. Dù sao cũng không cấp tiếp.
        raise InvalidRefreshTokenError("unknown session")
    return record


def revoke_all_sessions(session: Session, user_id: uuid.UUID, now: datetime) -> None:
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def rotate_refresh_token(
    session: Session,
    refresh_token: str,
    now: datetime | None = None,
    ip_address: str = "unknown",
) -> tuple[User, TokenPair]:
    now = now or datetime.now(UTC)
    record = _load_session_record(session, refresh_token)

    if record.revoked_at is not None:
        # Phân biệt hai kiểu token đã thu hồi, vì hậu quả rất khác nhau:
        #
        #  - Đã bị THAY THẾ khi xoay vòng (`replaced_by_token_id` khác NULL) mà
        #    vẫn quay lại: đúng ra chỉ một bên giữ nó, giờ có hai. Coi là bị
        #    đánh cắp -> cắt sạch mọi phiên của người dùng đó.
        #  - Bị thu hồi do ĐĂNG XUẤT: một tab cũ chưa biết là đã logout gửi
        #    lên là chuyện bình thường. Từ chối thôi, không đá văng các thiết
        #    bị khác của bác sĩ đang khám.
        if record.replaced_by_token_id is not None:
            revoke_all_sessions(session, record.user_id, now)
            # Sự kiện đáng giá nhất trong cả bảng: đây là tín hiệu duy nhất cho
            # thấy một refresh token đang tồn tại ở hai nơi.
            _record_auth_event(session, AuditAction.REFRESH_REUSE_DETECTED, record.user_id, ip_address, now)
            session.commit()
            raise InvalidRefreshTokenError("refresh token reuse detected")
        raise InvalidRefreshTokenError("session already revoked")

    if record.expires_at <= now:
        raise InvalidRefreshTokenError("session expired")

    user = session.get(User, record.user_id)
    if user is None:
        raise InvalidRefreshTokenError("unknown session")
    if not user.is_active:
        # Khoá tài khoản phải có hiệu lực chậm nhất sau một vòng đời access
        # token, không phải sau một vòng đời refresh token.
        revoke_all_sessions(session, user.id, now)
        session.commit()
        raise InactiveAccountError

    # Thu hồi token cũ và cấp token mới trong CÙNG một transaction: nếu tách
    # ra mà lần commit sau hỏng thì sẽ tồn tại hai refresh token còn sống, đúng
    # thứ mà cơ chế phát hiện dùng lại ở trên phải coi là bị đánh cắp.
    pair, rotated_token_id = _issue_token_pair(session, user, now)
    record.revoked_at = now
    record.replaced_by_token_id = rotated_token_id
    session.commit()
    return user, pair


def logout(
    session: Session,
    refresh_token: str,
    now: datetime | None = None,
    ip_address: str = "unknown",
) -> None:
    """Thu hồi đúng phiên được gửi lên. Các thiết bị khác vẫn đăng nhập."""
    now = now or datetime.now(UTC)
    try:
        record = _load_session_record(session, refresh_token)
    except InvalidRefreshTokenError:
        # Logout là thao tác idempotent: token đã hỏng/đã thu hồi thì mục tiêu
        # "phiên này không dùng được nữa" vốn đã đạt.
        return
    if record.revoked_at is None:
        record.revoked_at = now
        _record_auth_event(session, AuditAction.LOGOUT, record.user_id, ip_address, now)
        session.commit()
