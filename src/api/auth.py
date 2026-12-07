"""Route đăng nhập, xoay vòng token và quản lý tài khoản (BL-004)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.api.deps import CurrentUser, DbSession, require_roles
from src.models.database import AuditAction, User, UserRole
from src.models.schemas import (
    CreateUserRequest,
    LoginRequest,
    RefreshRequest,
    TokenResponse,
    UpdateMyPreferencesRequest,
    UpdateUserRequest,
    UserResponse,
)
from src.services import auth as auth_service
from src.services.audit import append_audit_log, client_ip_address
from src.services.security import hash_password

router = APIRouter(prefix="/auth", tags=["auth"])

# Thông điệp duy nhất cho cả "email không tồn tại" lẫn "sai mật khẩu": phân
# biệt hai trường hợp là tặng cho người dò một danh sách email có thật.
_INVALID_CREDENTIALS_DETAIL = "Email hoặc mật khẩu không đúng"


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, session: DbSession) -> TokenResponse:
    try:
        _, pair = auth_service.login(session, payload.email, payload.password, ip_address=client_ip_address(request))
    except auth_service.AccountLockedError as error:
        # 423 Locked, kèm Retry-After để frontend đếm ngược đúng số giây còn
        # lại thay vì bảo bác sĩ "thử lại sau".
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=(
                f"Tài khoản tạm khoá do đăng nhập sai quá nhiều lần. Thử lại sau {error.retry_after_seconds} giây."
            ),
            headers={"Retry-After": str(error.retry_after_seconds)},
        ) from error
    except auth_service.InactiveAccountError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tài khoản đã bị vô hiệu hoá") from error
    except auth_service.InvalidCredentialsError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_INVALID_CREDENTIALS_DETAIL,
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    return TokenResponse(**vars(pair))


@router.post("/refresh", response_model=TokenResponse)
def refresh(payload: RefreshRequest, request: Request, session: DbSession) -> TokenResponse:
    """Đổi refresh token lấy cặp token mới (token cũ bị thu hồi ngay).

    Đây là endpoint giữ cho bác sĩ không bị văng ra màn hình đăng nhập giữa ca
    khám: access token hết hạn thì frontend gọi thẳng vào đây.
    """
    try:
        _, pair = auth_service.rotate_refresh_token(
            session, payload.refresh_token, ip_address=client_ip_address(request)
        )
    except auth_service.InactiveAccountError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tài khoản đã bị vô hiệu hoá") from error
    except auth_service.InvalidRefreshTokenError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập không còn hợp lệ, vui lòng đăng nhập lại",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    return TokenResponse(**vars(pair))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(payload: RefreshRequest, request: Request, session: DbSession) -> Response:
    """Thu hồi phiên được gửi lên. Không cần access token còn hạn để gọi."""
    auth_service.logout(session, payload.refresh_token, ip_address=client_ip_address(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserResponse)
def read_current_user(user: CurrentUser) -> User:
    return user


@router.patch("/me/preferences", response_model=UserResponse)
def update_my_preferences(
    payload: UpdateMyPreferencesRequest,
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> User:
    """Bác sĩ đổi tuỳ chọn của chính mình.

    Đổi `review_profile` chỉ ảnh hưởng những bản nháp SINH RA SAU đó: mỗi note
    ghi lại profile lúc nó được tạo, nên bệnh án đã có không đổi cách hiển thị.
    """

    if user.review_profile == payload.review_profile:
        return user

    user.review_profile = payload.review_profile
    session.flush()
    # Mức độ rà soát bản nháp là quyết định an toàn, không phải sở thích giao
    # diện — ai đổi và đổi lúc nào phải tra được.
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.UPDATE_REVIEW_PROFILE,
        target_type="user",
        target_id=user.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(user)
    return user


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
def create_user(payload: CreateUserRequest, request: Request, user: CurrentUser, session: DbSession) -> User:
    """Tạo tài khoản — chỉ admin. Bác sĩ không tự tạo tài khoản cho nhau."""
    existing = session.scalar(select(User).where(func.lower(User.email) == payload.email.lower()))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email đã được sử dụng")

    created = User(
        email=payload.email.lower(),
        display_name=payload.display_name,
        hashed_password=hash_password(payload.password),
        role=payload.role.value,
    )
    session.add(created)
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.CREATE_USER,
        target_type="user",
        target_id=created.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(created)
    return created


@router.get(
    "/users",
    response_model=list[UserResponse],
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
def list_users(session: DbSession) -> list[User]:
    """Danh sách tài khoản — chỉ admin."""
    return list(session.scalars(select(User).order_by(User.display_name)).all())


@router.patch(
    "/users/{user_id}",
    response_model=UserResponse,
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
def update_user(
    user_id: uuid.UUID, payload: UpdateUserRequest, request: Request, user: CurrentUser, session: DbSession
) -> User:
    """Bật/tắt tài khoản — chỉ admin, không tự khoá chính mình."""
    if user_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Không thể tự đổi trạng thái tài khoản của chính mình"
        )

    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy tài khoản")

    target.is_active = payload.is_active
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.ACTIVATE_USER if payload.is_active else AuditAction.DEACTIVATE_USER,
        target_type="user",
        target_id=target.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(target)
    return target


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)
def delete_user(user_id: uuid.UUID, request: Request, user: CurrentUser, session: DbSession) -> None:
    """Xoá hẳn tài khoản — chỉ admin, không tự xoá chính mình.

    Tài khoản đã có hoạt động (đăng nhập, tạo ca khám...) luôn có dòng audit
    RESTRICT trỏ vào, nên xoá sẽ bị CSDL chặn — dùng khoá tài khoản thay thế.
    """
    if user_id == user.id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Không thể tự xoá tài khoản của chính mình")

    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy tài khoản")

    session.delete(target)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tài khoản này đã có hoạt động trong hệ thống, không xoá được. Hãy khoá tài khoản thay thế.",
        ) from None

    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.DELETE_USER,
        target_type="user",
        target_id=user_id,
        ip_address=client_ip_address(request),
    )
    session.commit()
