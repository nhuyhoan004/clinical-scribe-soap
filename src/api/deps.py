"""Dependency phân quyền dùng chung cho mọi route (BL-004).

Ba tầng, mỗi tầng chặn một loại lỗi khác nhau:

  1. `AccessTokenPerimeterMiddleware` — chặn request không có token hợp lệ ở
     ngoài rìa, kể cả với route mà lập trình viên quên khai báo dependency.
  2. `get_current_user` — đọc người dùng thật từ DB (bắt được tài khoản đã bị
     vô hiệu hoá sau khi token được cấp).
  3. `require_roles` / `get_accessible_encounter` — luật theo route và theo
     quyền sở hữu dữ liệu.
"""

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from src.db.session import get_db_session
from src.models.database import Encounter, Note, Transcript, User, UserRole
from src.services.security import ACCESS_TOKEN_TYPE, InvalidTokenError, TokenClaims, decode_token

DbSession = Annotated[Session, Depends(get_db_session)]

# auto_error=False để tự trả lỗi có `WWW-Authenticate` và thông điệp tiếng Việt
# đồng nhất với phần còn lại của API.
bearer_scheme = HTTPBearer(auto_error=False, description="Access token lấy từ POST /api/v1/auth/login")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_access_claims(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> TokenClaims:
    # Middleware ngoài rìa đã giải mã token rồi thì dùng lại kết quả, không
    # giải mã hai lần cho mỗi request.
    cached: TokenClaims | None = getattr(request.state, "token_claims", None)
    if cached is not None:
        return cached
    if credentials is None:
        raise _unauthorized("Thiếu access token")
    try:
        return decode_token(credentials.credentials, ACCESS_TOKEN_TYPE)
    except InvalidTokenError as error:
        raise _unauthorized(f"Access token không hợp lệ: {error}") from error


def get_current_user(session: DbSession, claims: Annotated[TokenClaims, Depends(get_access_claims)]) -> User:
    user = session.get(User, claims.user_id)
    if user is None:
        raise _unauthorized("Tài khoản không còn tồn tại")
    if not user.is_active:
        # Access token sống 15 phút nên vẫn còn hợp lệ về mặt chữ ký sau khi
        # khoá tài khoản; chỉ lần tra DB này mới chặn được.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tài khoản đã bị vô hiệu hoá")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    allowed = {role.value for role in roles}

    def dependency(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tài khoản không có quyền dùng chức năng này",
            )
        return user

    return dependency


def get_accessible_encounter(encounter_id: uuid.UUID, user: CurrentUser, session: DbSession) -> Encounter:
    """Ca khám mà người dùng hiện tại được phép đọc.

    Bác sĩ chỉ thấy ca khám của chính mình (ràng buộc C5 của yêu cầu sản phẩm: không
    truy cập chéo hồ sơ). Admin đọc được phần metadata theo bảng phân quyền ở
    docs/architecture/database_guide.md mục 4.

    Trả 403 chứ không 404 cho ca khám của bác sĩ khác: AC của BL-004 yêu cầu
    đúng mã này. Đánh đổi có ý thức — 403 xác nhận mã ca khám đó tồn tại, đổi
    lại thông điệp lỗi không đánh lừa bác sĩ đi tìm một ca khám "biến mất".
    Bản thân dữ liệu ca khám vẫn không lộ.
    """
    encounter = session.get(Encounter, encounter_id)
    if encounter is None or encounter.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy ca khám")
    if user.role == UserRole.ADMIN.value:
        return encounter
    if encounter.clinician_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ca khám này thuộc về bác sĩ khác",
        )
    return encounter


def get_accessible_note(note_id: uuid.UUID, user: CurrentUser, session: DbSession) -> Note:
    """Note mà người dùng hiện tại được phép đọc — chỉ bác sĩ phụ trách ca khám.

    Admin KHÔNG qua được (khác `get_accessible_encounter`): note là bệnh án, và
    ui-flow-wireframe mục 6 chốt admin không xem nội dung bệnh án.
    """
    note = session.get(Note, note_id)
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy note")
    encounter = session.get(Encounter, note.encounter_id)
    if encounter is None or encounter.clinician_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Note này thuộc ca khám của bác sĩ khác",
        )
    return note


def get_accessible_transcript(transcript_id: uuid.UUID, user: CurrentUser, session: DbSession) -> Transcript:
    """Transcript của ca khám do chính bác sĩ hiện tại phụ trách.

    Admin KHÔNG qua được: bảng phân quyền ở database_guide.md mục 4 cho
    `transcripts` là `C R U (mình)` với clinician và `—` với admin.
    """
    transcript = session.get(Transcript, transcript_id)
    if transcript is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy transcript")
    encounter = session.get(Encounter, transcript.encounter_id)
    if encounter is None or encounter.clinician_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Transcript này thuộc ca khám của bác sĩ khác",
        )
    return transcript
