"""
Pytest Configuration and Fixtures

Shared fixtures for all tests.
"""

import os

# CRITICAL: Set ALL required environment variables BEFORE any app imports
# The Settings class validates on import, so these must be set first
os.environ["APP_ENV"] = "testing"
os.environ["DEBUG"] = "false"
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://disruptor_test:disruptor_test@localhost/disruptor_test",
)
os.environ["REDIS_URL"] = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/1")
os.environ["SECRET_KEY"] = "test_secret_key_for_testing_only_32_chars_minimum"
os.environ["JWT_SECRET_KEY"] = "test_secret_key_for_testing_only_32_chars_min"
os.environ["ICECAST_ADMIN_PASSWORD"] = "test_icecast_admin"
os.environ["ICECAST_SOURCE_PASSWORD"] = "test_icecast_source"

# Now safe to import app modules
import subprocess
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
    async_sessionmaker,
    AsyncConnection,
)
from sqlalchemy.pool import NullPool

from app.main import app
from app.db.base import Base
from app.db.models import *  # noqa: F401, F403 - Import all models for metadata
from app.db.session import get_db
from app.core.security import get_password_hash, create_access_token
from app.utils.zfs import ZFSManager


class FakeZFS(list):
    """
    Stateful stand-in for `zfs` (and the mount unit's `systemctl start`).
    It is the list of commands issued, plus dataset state.

    as_root=True:  create also mounts (what root sees).
    as_root=False: create succeeds but can't mount, exactly as the delegated
                   service user sees on Linux; the mount unit then mounts it.
    """

    def __init__(self):
        super().__init__()
        self.datasets: dict[str, dict] = {}
        self.as_root = True
        self.mount_unit_works = True

    def _fail(self, cmd, stderr):
        from app.utils.zfs import ZFSError

        raise ZFSError(f"ZFS command failed: {stderr}")

    def run(self, cmd):
        self.append(cmd)
        ok = lambda out="": subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")  # noqa: E731
        if cmd[0] == "systemctl":
            # disruptor-zfs-mount@<slug>.service -> mount that tenant dataset
            slug = cmd[2].split("@", 1)[1].removesuffix(".service")
            for name, ds in self.datasets.items():
                if name.endswith(f"/tenants/{slug}") and self.mount_unit_works:
                    ds["mounted"] = "yes"
            return ok()
        verb, name = cmd[1], cmd[-1]
        if verb == "create":
            if name in self.datasets:
                self._fail(cmd, f"cannot create '{name}': dataset already exists")
            props = dict(a.split("=", 1) for a in cmd[2:-1] if "=" in a)
            props["mounted"] = "yes" if self.as_root else "no"
            self.datasets[name] = props
            if not self.as_root:
                self._fail(
                    cmd,
                    "filesystem successfully created, but it may only be mounted by root",
                )
            return ok()
        if verb == "list":
            if name not in self.datasets:
                self._fail(cmd, f"cannot open '{name}': dataset does not exist")
            return ok(name + "\n")
        if verb == "get" and "-o" in cmd and cmd[cmd.index("-o") + 1] == "value":
            prop = cmd[-2]
            return ok(self.datasets.get(name, {}).get(prop, "-") + "\n")
        if verb == "set":
            key, value = cmd[2].split("=", 1)
            self.datasets.setdefault(name, {})[key] = (
                value.removesuffix("G") if key == "quota" else value
            )
            return ok()
        return ok()  # snapshot, get (stats), ...


# Never run real ZFS commands from the test suite. On a host that has ZFS,
# tenant create/delete would otherwise create or destroy real datasets.
# Tests marked @pytest.mark.zfs opt out and use the real binary.
@pytest.fixture(autouse=True)
def fake_zfs(request, monkeypatch):
    """Fake zfs: the list of commands issued, plus dataset state."""
    fake = FakeZFS()
    if request.node.get_closest_marker("zfs"):
        yield fake
        return
    monkeypatch.setattr(ZFSManager, "_run_command", lambda self, cmd: fake.run(cmd))
    yield fake


class FakeSystemd:
    """In-memory stand-in for systemctl, tracking unit states."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self.states: dict[str, str] = {}
        self.fail_action: str | None = None

    def run(self, cmd):
        self.calls.append(cmd)
        action, unit = cmd[1], cmd[2]
        if action == self.fail_action:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        if action in ("start", "restart"):
            self.states[unit] = "active"
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if action == "stop":
            if unit not in self.states:
                return subprocess.CompletedProcess(
                    cmd,
                    5,
                    stdout="",
                    stderr=f"Failed to stop {unit}: Unit {unit} not loaded.",
                )
            self.states[unit] = "inactive"
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if action == "is-active":
            state = self.states.get(unit, "inactive")
            return subprocess.CompletedProcess(
                cmd, 0 if state == "active" else 3, stdout=f"{state}\n", stderr=""
            )
        raise AssertionError(f"unexpected systemctl call: {cmd}")


# Never touch real systemd or /opt from the suite: systemctl is faked and
# Liquidsoap configs / media dirs go to a per-test temp dir.
@pytest.fixture(autouse=True)
def fake_systemd(monkeypatch, tmp_path):
    from app.config import settings
    from app.services.stream_service import StreamService

    fake = FakeSystemd()
    monkeypatch.setattr(StreamService, "_run", lambda self, cmd: fake.run(cmd))
    monkeypatch.setattr(settings, "liquidsoap_config_dir", str(tmp_path / "liquidsoap"))
    monkeypatch.setattr(settings, "media_base_path", str(tmp_path / "media"))
    yield fake


@pytest.fixture(autouse=True)
def reset_login_rate_limit():
    """Each test starts with a fresh login rate-limit window."""
    from app.api.v1.auth import limiter

    limiter.reset()
    yield


# Test database engine - function scoped to avoid event loop issues
@pytest_asyncio.fixture(scope="function")
async def test_engine():
    """Create test database engine for each test function."""
    engine = create_async_engine(
        os.environ["DATABASE_URL"],
        poolclass=NullPool,
        echo=False,
    )

    # Create all tables (since there are no alembic migrations yet)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    # Drop all tables after each test
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


# Database connection with transaction rollback
@pytest_asyncio.fixture(scope="function")
async def db_connection(
    test_engine,
) -> AsyncGenerator[AsyncConnection, None]:
    """Create a connection with a transaction that will be rolled back."""
    async with test_engine.connect() as connection:
        # Start a transaction
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            # Always rollback - this ensures test isolation
            await transaction.rollback()


# Session factory with proper transaction isolation
@pytest_asyncio.fixture(scope="function")
async def db_session(
    db_connection: AsyncConnection,
) -> AsyncGenerator[AsyncSession, None]:
    """Create a database session bound to the rollback transaction."""
    # Create session bound to the connection (not the engine)
    async_session = async_sessionmaker(
        bind=db_connection,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with async_session() as session:
        # Use a nested transaction (savepoint) for the session
        nested = await session.begin_nested()
        try:
            yield session
        finally:
            # Rollback the savepoint
            if nested.is_active:
                await nested.rollback()


# Override FastAPI dependency - must be async
@pytest_asyncio.fixture(scope="function")
async def override_get_db(db_session: AsyncSession):
    """Override get_db dependency with test session."""

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    yield
    app.dependency_overrides.clear()


# HTTP client fixture
@pytest_asyncio.fixture(scope="function")
async def client(override_get_db) -> AsyncGenerator[AsyncClient, None]:
    """Create HTTP client for testing API endpoints."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac


# Sample data fixtures
@pytest_asyncio.fixture
async def sample_tenant(db_session: AsyncSession):
    """Create a sample tenant for testing."""
    from app.db.models.tenant import Tenant

    tenant = Tenant(
        slug="test-tenant",
        name="Test Tenant",
        storage_quota_gb=100,
        max_stations=5,
        is_active=True,
    )

    db_session.add(tenant)
    await db_session.flush()
    await db_session.refresh(tenant)

    return tenant


@pytest_asyncio.fixture
async def sample_user(db_session: AsyncSession, sample_tenant):
    """Create a sample user for testing."""
    from app.db.models.user import User

    user = User(
        tenant_id=sample_tenant.id,
        email="test@example.com",
        hashed_password=get_password_hash("testpassword123"),
        full_name="Test User",
        is_tenant_admin=False,
        is_active=True,
    )

    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)

    return user


@pytest_asyncio.fixture
async def sample_admin_user(db_session: AsyncSession, sample_tenant):
    """Create a sample admin user for testing."""
    from app.db.models.user import User

    user = User(
        tenant_id=sample_tenant.id,
        email="admin@example.com",
        hashed_password=get_password_hash("adminpassword123"),
        full_name="Admin User",
        is_tenant_admin=True,
        is_active=True,
    )

    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)

    return user


@pytest_asyncio.fixture
async def sample_superuser(db_session: AsyncSession):
    """Create a sample superuser for testing."""
    from app.db.models.user import User
    from app.db.models.tenant import Tenant

    # Create tenant for superuser
    tenant = Tenant(
        slug="superuser-tenant",
        name="Superuser Tenant",
        storage_quota_gb=1000,
        max_stations=100,
        is_active=True,
    )
    db_session.add(tenant)
    await db_session.flush()

    user = User(
        tenant_id=tenant.id,
        email="superuser@example.com",
        hashed_password=get_password_hash("superpassword123"),
        full_name="Super User",
        is_superuser=True,
        is_active=True,
    )

    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)

    return user


@pytest_asyncio.fixture
async def sample_station(db_session: AsyncSession, sample_tenant):
    """Create a sample station for testing."""
    from app.db.models.station import Station

    station = Station(
        tenant_id=sample_tenant.id,
        name="Test Station",
        short_name="test-station",
        description="Test station for unit tests",
        liquidsoap_port=1234,
        harbor_port=8001,
        icecast_mount_point="/test",
        is_active=True,
    )

    db_session.add(station)
    await db_session.flush()
    await db_session.refresh(station)

    return station


# Auth headers fixtures - MUST be async since they depend on async fixtures
@pytest_asyncio.fixture
async def auth_headers(sample_user):
    """Create authentication headers for testing."""
    access_token = create_access_token(data={"sub": str(sample_user.id)})
    return {"Authorization": f"Bearer {access_token}"}


@pytest_asyncio.fixture
async def admin_auth_headers(sample_admin_user):
    """Create admin authentication headers for testing."""
    access_token = create_access_token(data={"sub": str(sample_admin_user.id)})
    return {"Authorization": f"Bearer {access_token}"}


@pytest_asyncio.fixture
async def superuser_auth_headers(sample_superuser):
    """Create superuser authentication headers for testing."""
    access_token = create_access_token(data={"sub": str(sample_superuser.id)})
    return {"Authorization": f"Bearer {access_token}"}
