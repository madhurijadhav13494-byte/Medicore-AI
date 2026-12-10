from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import ConnectionPool, Redis

from app.db import redis as db_redis
from app.main import app


def test_create_redis_pool_and_client_configuration() -> None:
    pool = db_redis.create_redis_pool(
        "redis://localhost:6379/2",
        max_connections=15,
        socket_connect_timeout=1.5,
        socket_timeout=1.5,
    )
    assert isinstance(pool, ConnectionPool)
    assert pool.max_connections == 15
    assert pool.connection_kwargs["db"] == 2
    assert pool.connection_kwargs["decode_responses"] is True

    client = db_redis.create_redis_client(pool)
    assert isinstance(client, Redis)
    assert client.connection_pool is pool


async def test_get_redis_yields_shared_client() -> None:
    gen = db_redis.get_redis()
    yielded = await anext(gen)
    assert yielded is db_redis.redis_client
    await gen.aclose()


async def test_dispose_redis_closes_client_and_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_client = AsyncMock(spec=Redis)
    mock_pool = AsyncMock(spec=ConnectionPool)
    monkeypatch.setattr(db_redis, "redis_client", mock_client)
    monkeypatch.setattr(db_redis, "redis_pool", mock_pool)

    await db_redis.dispose_redis()
    mock_client.aclose.assert_awaited_once()
    mock_pool.disconnect.assert_awaited_once()


def _make_mock_redis() -> AsyncMock:
    return AsyncMock()


async def test_session_state_helpers() -> None:
    mock_client = _make_mock_redis()
    mock_client.get.return_value = '{"user_id": "u-1", "hospital_id": "h-1"}'
    mock_client.delete.return_value = 1
    mock_client.expire.return_value = True

    await db_redis.set_session(
        "sess-123",
        {"user_id": "u-1", "hospital_id": "h-1"},
        ttl_seconds=900,
        client=mock_client,
    )
    mock_client.set.assert_awaited_once_with(
        "medicore:session:sess-123",
        '{"user_id": "u-1", "hospital_id": "h-1"}',
        ex=900,
    )

    loaded = await db_redis.get_session("sess-123", client=mock_client)
    assert loaded == {"user_id": "u-1", "hospital_id": "h-1"}

    assert await db_redis.touch_session("sess-123", ttl_seconds=600, client=mock_client) is True
    mock_client.expire.assert_awaited_once_with("medicore:session:sess-123", 600)

    assert await db_redis.delete_session("sess-123", client=mock_client) is True
    mock_client.delete.assert_awaited_once_with("medicore:session:sess-123")


async def test_session_helpers_validate_inputs() -> None:
    mock_client = _make_mock_redis()
    with pytest.raises(ValueError, match="session_id must not be empty"):
        await db_redis.set_session("  ", {"user_id": "u-1"}, ttl_seconds=60, client=mock_client)

    with pytest.raises(ValueError, match="ttl_seconds must be positive"):
        await db_redis.set_session("sess-1", {"user_id": "u-1"}, ttl_seconds=0, client=mock_client)

    with pytest.raises(ValueError, match="ttl_seconds must be positive"):
        await db_redis.touch_session("sess-1", ttl_seconds=-5, client=mock_client)


async def test_cache_helpers() -> None:
    mock_client = _make_mock_redis()
    mock_client.get.side_effect = ['{"count": 42}', None]
    mock_client.delete.return_value = 1

    await db_redis.cache_set("tenant:h-1:stats", {"count": 42}, ttl_seconds=120, client=mock_client)
    mock_client.set.assert_awaited_once_with(
        "medicore:cache:tenant:h-1:stats",
        '{"count": 42}',
        ex=120,
    )

    assert await db_redis.cache_get("tenant:h-1:stats", client=mock_client) == {"count": 42}
    assert await db_redis.cache_get("missing", client=mock_client) is None
    assert await db_redis.cache_delete("tenant:h-1:stats", client=mock_client) is True


async def test_job_queue_helpers() -> None:
    mock_client = _make_mock_redis()
    mock_client.rpush.return_value = 1
    mock_client.llen.return_value = 1
    mock_client.lpop.side_effect = ['{"job_id": "j-1", "type": "ingest"}', None]
    mock_client.blpop.side_effect = [
        ("medicore:queue:rag_ingest", '{"job_id": "j-2", "type": "ingest"}'),
        None,
    ]

    length = await db_redis.enqueue_job(
        "rag_ingest",
        {"job_id": "j-1", "type": "ingest"},
        client=mock_client,
    )
    assert length == 1
    mock_client.rpush.assert_awaited_once_with(
        "medicore:queue:rag_ingest",
        '{"job_id": "j-1", "type": "ingest"}',
    )

    assert await db_redis.get_queue_length("rag_ingest", client=mock_client) == 1
    assert await db_redis.dequeue_job("rag_ingest", client=mock_client) == {
        "job_id": "j-1",
        "type": "ingest",
    }
    assert await db_redis.dequeue_job("rag_ingest", client=mock_client) is None

    assert await db_redis.dequeue_job("rag_ingest", timeout=5, client=mock_client) == {
        "job_id": "j-2",
        "type": "ingest",
    }
    assert await db_redis.dequeue_job("rag_ingest", timeout=5, client=mock_client) is None

    with pytest.raises(ValueError, match="timeout must be non-negative"):
        await db_redis.dequeue_job("rag_ingest", timeout=-1, client=mock_client)


async def test_check_redis_health_success_and_failure() -> None:
    healthy_client = _make_mock_redis()
    healthy_client.ping.return_value = True
    assert await db_redis.check_redis_health(client=healthy_client) == {
        "status": "ok",
        "namespaces": ["session", "cache", "queue"],
    }

    failing_client = _make_mock_redis()
    failing_client.ping.side_effect = ConnectionRefusedError("redis unavailable")
    result = await db_redis.check_redis_health(client=failing_client)
    assert result["status"] == "error"
    assert result["namespaces"] == ["session", "cache", "queue"]
    assert "redis unavailable" in result["error"]


def test_system_status_endpoint_reports_redis_failure(monkeypatch: pytest.MonkeyPatch) -> None:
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
        AsyncMock(
            return_value={
                "status": "error",
                "namespaces": ["session", "cache", "queue"],
                "error": "redis unavailable",
            }
        ),
    )

    client = TestClient(app)
    response = client.get("/api/v1/status")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["cache"]["status"] == "error"
    assert payload["cache"]["error"] == "redis unavailable"
