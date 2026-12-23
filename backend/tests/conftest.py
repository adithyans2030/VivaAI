"""Pytest configuration and asynchronous fixtures."""

import os
import tempfile

# Set testing environment variables before any app modules are loaded
os.environ["ENVIRONMENT"] = "testing"
# Several tests create accounts through public sign-up; production keeps it off by default.
os.environ["ALLOW_SELF_REGISTRATION"] = "true"
os.environ["DEMO_MODE"] = "true"
os.environ["STT_PROVIDER"] = "mock"
os.environ["LLM_PROVIDER"] = "mock"
# Per-role models in a developer's .env would otherwise send test questions to a real model.
os.environ["EXAMINER_LLM_PROVIDER"] = ""
os.environ["EXAMINER_MODEL"] = ""
os.environ["GRADER_LLM_PROVIDER"] = ""
os.environ["GRADER_MODEL"] = ""
# Real API keys in a developer's .env must never be used by tests.
os.environ["GEMINI_API_KEY"] = ""
os.environ["EXAMINER_GEMINI_API_KEY"] = ""
os.environ["GRADER_GEMINI_API_KEY"] = ""
os.environ["GROK_API_KEY"] = ""
# A developer's .env may point at a Moodle sandbox; tests that need LTI configure it themselves.
os.environ["LTI_ISSUER"] = ""
os.environ["LTI_CLIENT_ID"] = ""
os.environ["LTI_DEPLOYMENT_IDS"] = ""

# Keep uploads, recordings and the vector store out of the real ./data directory.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="vivaiq-test-data-")
os.environ["AUDIO_STORAGE_PATH"] = os.path.join(os.environ["DATA_DIR"], "audio")
os.environ["PROCTORING_STORAGE_PATH"] = os.path.join(os.environ["DATA_DIR"], "proctoring")
os.environ["DOCUMENT_STORAGE_PATH"] = os.path.join(os.environ["DATA_DIR"], "documents")
os.environ["CHROMA_PERSIST_PATH"] = os.path.join(os.environ["DATA_DIR"], "chromadb")

import time
from typing import Any, AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.main import app
from app.models.user import User, UserRole
from app.services import background_grading
from app.ws import session_handler as ws_handler

# In-memory SQLite for testing
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    future=True,
)

test_async_session = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


# Captured before any test patches it.
_real_schedule = background_grading.schedule


def route_background_grading(monkeypatch: pytest.MonkeyPatch, factory: Any) -> None:
    """Send background grading to the given database, or turn it off with factory=None.

    schedule() binds the real session factory as a default argument when the module loads, so
    patching app.core.database is not enough: the WebSocket handler's import and the module's own
    name (used by queue_completion) are both replaced.

    A test that turns grading on must call wait_for_background_grading() before its TestClient
    closes: a job cut off with its event loop leaves the shared test connection locked.
    """

    def schedule(session_id: str, session_factory: Any = None) -> None:
        if factory is not None:
            _real_schedule(session_id, factory)

    monkeypatch.setattr(background_grading, "schedule", schedule)
    monkeypatch.setattr(ws_handler, "schedule_grading", schedule)


def wait_for_background_grading(timeout: float = 10.0) -> None:
    """Block until every scheduled grading job has finished (for TestClient tests, whose event
    loop runs in another thread)."""
    deadline = time.monotonic() + timeout
    while background_grading._jobs:
        if time.monotonic() > deadline:
            raise AssertionError(f"Background grading still running after {timeout} s")
        time.sleep(0.02)


@pytest.fixture(autouse=True)
def background_grading_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Background grading is off unless a test turns it on, and never touches the real database."""
    route_background_grading(monkeypatch, None)


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
async def setup_test_db() -> AsyncGenerator[None, None]:
    """Create all tables before each test and enforce mock providers for fast, deterministic CI."""
    import app.services.examiner as examiner_module
    import app.services.grader as grader_module
    import app.services.stt as stt_module
    from app.core.config import settings

    prev_env = settings.ENVIRONMENT
    prev_demo = settings.DEMO_MODE
    prev_llm = settings.LLM_PROVIDER
    prev_stt = settings.STT_PROVIDER

    settings.ENVIRONMENT = "testing"
    settings.DEMO_MODE = True
    settings.LLM_PROVIDER = "mock"
    settings.STT_PROVIDER = "mock"
    examiner_module._examiner_instance = None
    grader_module._grader_instance = None
    stt_module._stt_instance = None

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    settings.ENVIRONMENT = prev_env
    settings.DEMO_MODE = prev_demo
    settings.LLM_PROVIDER = prev_llm
    settings.STT_PROVIDER = prev_stt
    examiner_module._examiner_instance = None
    grader_module._grader_instance = None
    stt_module._stt_instance = None


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide a database session for test setup."""
    async with test_async_session() as session:
        yield session


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Asynchronous HTTP test client with DB dependency override."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest.fixture
async def teacher_user(db_session: AsyncSession) -> User:
    """Create a default teacher user."""
    teacher = User(
        email="teacher@vivaiq.edu",
        hashed_password=get_password_hash("teacher123"),
        full_name="Prof. Alan Turing",
        role=UserRole.TEACHER,
        is_active=True,
    )
    db_session.add(teacher)
    await db_session.commit()
    await db_session.refresh(teacher)
    return teacher


@pytest.fixture
async def student_user(db_session: AsyncSession) -> User:
    """Create a default student user."""
    student = User(
        email="student@vivaiq.edu",
        hashed_password=get_password_hash("student123"),
        full_name="Ada Lovelace",
        role=UserRole.STUDENT,
        is_active=True,
    )
    db_session.add(student)
    await db_session.commit()
    await db_session.refresh(student)
    return student


@pytest.fixture
async def admin_user(db_session: AsyncSession) -> User:
    """Create a default administrator user."""
    admin = User(
        email="admin@vivaiq.edu",
        hashed_password=get_password_hash("admin123"),
        full_name="System Administrator",
        role=UserRole.ADMIN,
        is_active=True,
    )
    db_session.add(admin)
    await db_session.commit()
    await db_session.refresh(admin)
    return admin
