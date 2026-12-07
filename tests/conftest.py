import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from src.db.session import get_db_session
from src.main import app
from src.models.database import (
    Encounter,
    IcdCode,
    IcdSuggestionStatus,
    MissingFieldSeverity,
    Note,
    NoteIcdSuggestion,
    NoteMissingField,
    NoteStatus,
    Patient,
    Transcript,
    User,
    UserRole,
)
from src.services.security import hash_password


@pytest_asyncio.fixture
async def client():
    """Async HTTP client for testing API endpoints."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def mock_llm():
    """Mock LLM to avoid calling OpenAI during tests.

    Usage in test:
        def test_something(mock_llm):
            # LLM calls will return mock response instead of hitting OpenAI
            ...
    """
    mock = AsyncMock()
    mock.ainvoke.return_value = AsyncMock(content="Mocked LLM response")
    return mock


# ---- Postgres-backed fixtures (BL-004) --------------------------------------
#
# Luật đăng nhập chạm vào CHECK constraint, kiểu UUID/JSONB và UPDATE ...
# RETURNING của Postgres, nên test bằng SQLite sẽ chứng minh sai thứ. Máy nào
# không có Postgres thì các test này *skip* chứ không *fail* — CI dựng sẵn một
# service Postgres (xem .github/workflows/ci.yml) nên ở đó chúng luôn chạy.


def _test_database_url() -> str:
    # TEST_DATABASE_URL để trỏ sang một DB riêng cho test; không có thì dùng
    # DATABASE_URL đang export (CI đặt sẵn); không có nữa thì DB của Compose.
    return (
        os.getenv("TEST_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql+psycopg://clinical:clinical@localhost:5432/clinical_notes"
    )


@pytest.fixture(scope="session")
def db_engine():
    engine = sqlalchemy.create_engine(_test_database_url(), pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            missing = {"users", "refresh_tokens", "encounters"} - set(sqlalchemy.inspect(connection).get_table_names())
        if missing:
            pytest.skip(f"Postgres thiếu bảng {sorted(missing)} — chạy `alembic upgrade head` trước")
    except sqlalchemy.exc.OperationalError as error:
        pytest.skip(f"Không kết nối được Postgres cho test: {error}")
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(db_engine) -> Iterator[Session]:
    """Session nằm trong một transaction bị rollback ở cuối mỗi test.

    Code nghiệp vụ có gọi `commit()` thật (bộ đếm đăng nhập sai phải sống sót
    qua một request thất bại). Bọc ngoài bằng một transaction của connection
    khiến commit đó chỉ kết thúc SAVEPOINT bên trong, còn rollback cuối cùng
    vẫn xoá sạch — test không để lại dữ liệu trong DB dev.
    """
    connection = db_engine.connect()
    transaction = connection.begin()
    # autoflush=False khớp với `create_session_factory()` của ứng dụng. Để mặc
    # định True thì mỗi câu SELECT tự flush hộ, và test sẽ bỏ lọt đúng loại lỗi
    # thứ tự flush mà production gặp (INSERT phát sau UPDATE trỏ vào nó).
    session = Session(bind=connection, join_transaction_mode="create_savepoint", autoflush=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest_asyncio.fixture
async def api(db_session: Session):
    """HTTP client dùng chung transaction với `db_session`."""
    app.dependency_overrides[get_db_session] = lambda: db_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.pop(get_db_session, None)


@pytest.fixture
def user_factory(db_session: Session):
    """Tạo tài khoản test với email không trùng giữa các lần chạy."""

    def create(
        password: str = "mat-khau-rat-dai-2026",
        role: UserRole = UserRole.CLINICIAN,
        is_active: bool = True,
        display_name: str = "BS. Test",
    ) -> User:
        user = User(
            email=f"test-{uuid.uuid4().hex}@clinic.example",
            display_name=display_name,
            hashed_password=hash_password(password),
            role=role.value,
            is_active=is_active,
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)
        return user

    return create


@pytest.fixture
def patient_factory(db_session: Session):
    """Bệnh nhân giả lập độc lập — BL-010 cần tạo trước rồi mới POST /encounters."""

    def create(creator: User) -> Patient:
        patient = Patient(
            patient_identifier=f"BN-{uuid.uuid4().hex[:10]}",
            legal_name="Bệnh nhân giả lập",
            created_by_user_id=creator.id,
        )
        db_session.add(patient)
        db_session.commit()
        db_session.refresh(patient)
        return patient

    return create


@pytest.fixture
def encounter_factory(db_session: Session):
    """Ca khám thuộc về một bác sĩ cụ thể (kèm bệnh nhân giả lập)."""

    def create(clinician: User) -> Encounter:
        patient = Patient(
            patient_identifier=f"BN-{uuid.uuid4().hex[:10]}",
            legal_name="Bệnh nhân giả lập",
            created_by_user_id=clinician.id,
        )
        db_session.add(patient)
        db_session.flush()

        encounter = Encounter(
            patient_id=patient.id,
            clinician_id=clinician.id,
            occurred_at=datetime.now(UTC),
            encounter_type="Khám mới",
        )
        db_session.add(encounter)
        db_session.commit()
        db_session.refresh(encounter)
        return encounter

    return create


@pytest.fixture
def note_factory(db_session: Session):
    """Note gắn với một ca khám. Tạo note `approved` phải truyền `signer` là
    bác sĩ phụ trách — CHECK `ck_notes_signoff_complete` và FK ghép đòi vậy.
    """

    def create(
        encounter: Encounter,
        author: User,
        status: NoteStatus = NoteStatus.DRAFT,
        signer: User | None = None,
    ) -> Note:
        note = Note(
            patient_id=encounter.patient_id,
            encounter_id=encounter.id,
            author_id=author.id,
            status=status,
            signed_by_user_id=signer.id if signer is not None else None,
            signed_at=datetime.now(UTC) if signer is not None else None,
            subjective="Đau đầu 2 ngày.",
        )
        db_session.add(note)
        db_session.commit()
        db_session.refresh(note)
        return note

    return create


@pytest.fixture
def transcript_factory(db_session: Session):
    """Transcript đã chuẩn hoá, sẵn sàng cho agent (BL-016)."""

    def create(
        encounter: Encounter,
        *,
        content: str = "Bệnh nhân: đau đầu 2 ngày.\nBác sĩ: theo dõi thêm.",
        processing_status: str = "ready",
    ) -> Transcript:
        transcript = Transcript(
            encounter_id=encounter.id,
            source="paste",
            raw_content=content,
            content=content,
            language="vi",
            processing_status=processing_status,
        )
        db_session.add(transcript)
        db_session.commit()
        db_session.refresh(transcript)
        return transcript

    return create


@pytest.fixture
def missing_field_factory(db_session: Session):
    """Mục checklist gắn vào note (BL-053). `field` unique theo note."""

    def create(
        note: Note,
        *,
        field: str | None = None,
        severity: MissingFieldSeverity = MissingFieldSeverity.WARNING,
        reason: str = "Không nhắc tới trong transcript",
        question_hint: str = "Bệnh nhân có dị ứng thuốc nào không?",
    ) -> NoteMissingField:
        item = NoteMissingField(
            note_id=note.id,
            field=field or f"muc_{uuid.uuid4().hex[:6]}",
            severity=severity.value,
            reason=reason,
            question_hint=question_hint,
        )
        db_session.add(item)
        db_session.commit()
        db_session.refresh(item)
        return item

    return create


@pytest.fixture
def icd_suggestion_factory(db_session: Session):
    """Gợi ý ICD gắn vào note, kèm mã trong danh mục (BL-054).

    Mã tạo mới mỗi lần gọi: `icd_codes.code` là unique nên dùng lại một mã cố
    định sẽ làm test thứ hai đổ vì trùng khoá.
    """

    def create(
        note: Note,
        *,
        status: IcdSuggestionStatus = IcdSuggestionStatus.SUGGESTED,
        confidence: float | None = 0.9,
        rationale: str | None = "Khớp triệu chứng đau đầu trong transcript.",
        description: str = "Đau đầu, không xác định",
        rank: int | None = None,
    ) -> NoteIcdSuggestion:
        code = IcdCode(code=f"T{uuid.uuid4().hex[:6].upper()}", description=description)
        db_session.add(code)
        db_session.flush()

        suggestion = NoteIcdSuggestion(
            note_id=note.id,
            icd_code_id=code.id,
            rank=rank,
            confidence=confidence,
            rationale=rationale,
            status=status.value,
        )
        db_session.add(suggestion)
        db_session.commit()
        db_session.refresh(suggestion)
        return suggestion

    return create


@pytest.fixture
def auth_headers(api):
    """Đăng nhập thật qua HTTP rồi trả về header Authorization."""

    async def login(user: User, password: str = "mat-khau-rat-dai-2026") -> dict[str, str]:
        response = await api.post("/api/v1/auth/login", json={"email": user.email, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return login
