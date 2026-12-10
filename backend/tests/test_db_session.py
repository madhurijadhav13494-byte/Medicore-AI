from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db import session as db_session
from app.main import app


def test_engine_and_session_factory_configuration() -> None:
    test_engine = db_session.create_db_engine(
        "postgresql+asyncpg://user:pass@localhost:5432/medicore_test",
        echo=False,
        pool_size=5,
        max_overflow=10,
    )
    assert isinstance(test_engine, AsyncEngine)
    assert test_engine.url.drivername == "postgresql+asyncpg"
    assert test_engine.pool._pre_ping is True
    assert event.contains(
        test_engine.sync_engine,
        "connect",
        db_session._register_pgvector_on_connect,
    )

    factory = db_session.create_session_factory(test_engine)
    assert factory.kw["expire_on_commit"] is False
    assert factory.kw["autoflush"] is False


def test_register_pgvector_on_connect_invokes_run_async(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_register = AsyncMock()
    monkeypatch.setattr(db_session, "register_vector", mock_register)

    fake_raw_conn = object()

    class FakeDbApiConn:
        def run_async(self, fn):
            import asyncio

            return asyncio.run(fn(fake_raw_conn))

    db_session._register_pgvector_on_connect(FakeDbApiConn(), None)
    mock_register.assert_awaited_once_with(fake_raw_conn)


def test_register_pgvector_on_connect_handles_missing_extension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_register = AsyncMock(side_effect=ValueError("unknown type: public.vector"))
    monkeypatch.setattr(db_session, "register_vector", mock_register)

    class FakeDbApiConn:
        def run_async(self, fn):
            import asyncio

            return asyncio.run(fn(object()))

    db_session._register_pgvector_on_connect(FakeDbApiConn(), None)
    mock_register.assert_awaited_once()


async def test_get_db_yields_session_and_rolls_back_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_session = AsyncMock(spec=AsyncSession)
    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_session
    mock_cm.__aexit__.return_value = False

    monkeypatch.setattr(db_session, "AsyncSessionLocal", lambda: mock_cm)

    gen = db_session.get_db()
    yielded = await anext(gen)
    assert yielded is mock_session

    with pytest.raises(RuntimeError, match="boom"):
        await gen.athrow(RuntimeError("boom"))

    mock_session.rollback.assert_awaited_once()


async def test_set_tenant_context_executes_set_config() -> None:
    mock_session = AsyncMock(spec=AsyncSession)
    await db_session.set_tenant_context(mock_session, "hosp-123")
    mock_session.execute.assert_awaited_once()

    with pytest.raises(ValueError, match="hospital_id must not be empty"):
        await db_session.set_tenant_context(mock_session, "   ")


async def test_check_database_health_success_with_pgvector() -> None:
    select_one_result = MagicMock()
    pgvector_result = MagicMock()
    pgvector_result.scalar_one_or_none.return_value = "0.8.0"

    mock_session = AsyncMock(spec=AsyncSession)
    mock_session.execute.side_effect = [select_one_result, pgvector_result]

    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_session
    mock_cm.__aexit__.return_value = False

    status = await db_session.check_database_health(session_factory=lambda: mock_cm)
    assert status == {
        "status": "ok",
        "dialect": "postgresql+asyncpg",
        "pgvector_enabled": True,
        "pgvector_version": "0.8.0",
    }


async def test_check_database_health_handles_connection_failure() -> None:
    mock_cm = AsyncMock()
    mock_cm.__aenter__.side_effect = ConnectionRefusedError("postgres unavailable")

    status = await db_session.check_database_health(session_factory=lambda: mock_cm)
    assert status["status"] == "error"
    assert status["pgvector_enabled"] is False
    assert status["pgvector_version"] is None
    assert "postgres unavailable" in status["error"]


async def test_check_migration_status_success() -> None:
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = "0001_enable_pgvector"

    mock_session = AsyncMock(spec=AsyncSession)
    mock_session.execute.return_value = revision_result

    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_session
    mock_cm.__aexit__.return_value = False

    status = await db_session.check_migration_status(session_factory=lambda: mock_cm)
    assert status == {
        "status": "ok",
        "current_revision": "0001_enable_pgvector",
    }


async def test_check_migration_status_handles_error() -> None:
    mock_cm = AsyncMock()
    mock_cm.__aenter__.side_effect = RuntimeError("alembic_version missing")

    status = await db_session.check_migration_status(session_factory=lambda: mock_cm)
    assert status["status"] == "error"
    assert status["current_revision"] is None
    assert "alembic_version missing" in status["error"]


def test_system_status_endpoint_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.main.check_database_health",
        AsyncMock(
            return_value={
                "status": "ok",
                "dialect": "postgresql+asyncpg",
                "pgvector_enabled": True,
                "pgvector_version": "0.8.0",
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_migration_status",
        AsyncMock(
            return_value={
                "status": "ok",
                "current_revision": "0001_enable_pgvector",
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_redis_health",
        AsyncMock(return_value={"status": "ok", "namespaces": ["session", "cache", "queue"]}),
    )
    monkeypatch.setattr(
        "app.main.check_storage_health",
        AsyncMock(
            return_value={
                "status": "ok",
                "bucket": "medicore-documents",
                "encryption": "AES256",
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_worker_health",
        AsyncMock(return_value={"status": "ok", "backend": "arq"}),
    )

    client = TestClient(app)
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"]["pgvector_enabled"] is True
    assert payload["migrations"]["status"] == "ok"
    assert payload["migrations"]["current_revision"] == "0001_enable_pgvector"
    assert payload["cache"]["status"] == "ok"
    assert payload["storage"]["status"] == "ok"


def test_system_status_endpoint_degraded_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.main.check_database_health",
        AsyncMock(
            return_value={
                "status": "error",
                "dialect": "postgresql+asyncpg",
                "pgvector_enabled": False,
                "pgvector_version": None,
                "error": "connection refused",
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_migration_status",
        AsyncMock(
            return_value={
                "status": "error",
                "current_revision": None,
                "error": "connection refused",
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_redis_health",
        AsyncMock(return_value={"status": "ok", "namespaces": ["session", "cache", "queue"]}),
    )

    client = TestClient(app)
    response = client.get("/api/v1/status")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["database"]["status"] == "error"
    assert payload["migrations"]["status"] == "error"
