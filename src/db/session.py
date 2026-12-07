from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from src.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # Một engine cho cả tiến trình: engine giữ connection pool, tạo mới mỗi
    # request là mở lại kết nối Postgres mỗi request.
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def create_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autocommit=False, autoflush=False)


def get_db_session() -> Iterator[Session]:
    """Dependency của FastAPI: mở session theo vòng đời một request.

    Không commit hộ ở đây — tầng service tự quyết định ranh giới transaction
    (xem `src/services/auth.py`), còn chỗ này chỉ đảm bảo session luôn được
    đóng và rollback nếu route ném exception.
    """
    with create_session_factory()() as session:
        try:
            yield session
        except Exception:
            session.rollback()
            raise
