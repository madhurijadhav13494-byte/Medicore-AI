import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import redis.asyncio as aioredis
from redis.asyncio import ConnectionPool, Redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

SESSION_PREFIX = "medicore:session:"
CACHE_PREFIX = "medicore:cache:"
QUEUE_PREFIX = "medicore:queue:"
REDIS_NAMESPACES = ("session", "cache", "queue")


def _build_key(prefix: str, identifier: str, label: str = "key") -> str:
    """Validate and namespace a Redis key."""
    normalized = identifier.strip()
    if not normalized:
        raise ValueError(f"{label} must not be empty")
    return f"{prefix}{normalized}"


def _validate_ttl(ttl_seconds: int) -> None:
    """Ensure Redis TTL is a positive integer."""
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")


def create_redis_pool(
    redis_url: str | None = None,
    *,
    max_connections: int = 20,
    socket_connect_timeout: float = 2.0,
    socket_timeout: float = 2.0,
    decode_responses: bool = True,
) -> ConnectionPool:
    """Create a configured async Redis connection pool."""
    settings = get_settings()
    url = redis_url or settings.redis_url.get_secret_value()
    return aioredis.ConnectionPool.from_url(
        url,
        max_connections=max_connections,
        socket_connect_timeout=socket_connect_timeout,
        socket_timeout=socket_timeout,
        decode_responses=decode_responses,
    )


def create_redis_client(
    pool: ConnectionPool | None = None,
    redis_url: str | None = None,
    *,
    decode_responses: bool = True,
) -> Redis:
    """Create an async Redis client bound to a connection pool."""
    target_pool = pool or create_redis_pool(redis_url, decode_responses=decode_responses)
    return aioredis.Redis(connection_pool=target_pool)


redis_pool: ConnectionPool = create_redis_pool()
redis_client: Redis = create_redis_client(redis_pool)


async def get_redis() -> AsyncIterator[Redis]:
    """Yield the shared async Redis client for FastAPI request handlers."""
    yield redis_client


async def dispose_redis() -> None:
    """Close the module-level Redis client and disconnect its connection pool."""
    await redis_client.aclose()
    await redis_pool.disconnect()


async def _set_json(
    key: str,
    value: Any,
    ttl_seconds: int,
    client: Redis | None = None,
) -> None:
    """Serialize value as JSON and store it in Redis with a TTL."""
    _validate_ttl(ttl_seconds)
    target = client or redis_client
    await target.set(key, json.dumps(value), ex=ttl_seconds)


async def _get_json(key: str, client: Redis | None = None) -> Any | None:
    """Fetch a JSON-encoded value from Redis, returning None when absent."""
    target = client or redis_client
    raw = await target.get(key)
    if raw is None:
        return None
    return json.loads(raw)


async def _delete_key(key: str, client: Redis | None = None) -> bool:
    """Delete a Redis key and return True if it existed."""
    target = client or redis_client
    return bool(await target.delete(key))


# ---------------------------------------------------------------------------
# Session state helpers
# ---------------------------------------------------------------------------


async def set_session(
    session_id: str,
    payload: dict[str, Any],
    ttl_seconds: int,
    client: Redis | None = None,
) -> None:
    """Store user/auth session state in Redis with an expiration TTL."""
    key = _build_key(SESSION_PREFIX, session_id, label="session_id")
    await _set_json(key, payload, ttl_seconds, client=client)


async def get_session(
    session_id: str,
    client: Redis | None = None,
) -> dict[str, Any] | None:
    """Retrieve session state from Redis by session_id."""
    key = _build_key(SESSION_PREFIX, session_id, label="session_id")
    data = await _get_json(key, client=client)
    return data if isinstance(data, dict) else None


async def delete_session(
    session_id: str,
    client: Redis | None = None,
) -> bool:
    """Delete a session from Redis (logout / revocation)."""
    key = _build_key(SESSION_PREFIX, session_id, label="session_id")
    return await _delete_key(key, client=client)


async def touch_session(
    session_id: str,
    ttl_seconds: int,
    client: Redis | None = None,
) -> bool:
    """Refresh the expiration TTL of an existing session."""
    _validate_ttl(ttl_seconds)
    key = _build_key(SESSION_PREFIX, session_id, label="session_id")
    target = client or redis_client
    return bool(await target.expire(key, ttl_seconds))


# ---------------------------------------------------------------------------
# Caching helpers
# ---------------------------------------------------------------------------


async def cache_set(
    key: str,
    value: Any,
    ttl_seconds: int = 300,
    client: Redis | None = None,
) -> None:
    """Store a JSON-serializable value in the application cache."""
    namespaced = _build_key(CACHE_PREFIX, key, label="cache key")
    await _set_json(namespaced, value, ttl_seconds, client=client)


async def cache_get(
    key: str,
    client: Redis | None = None,
) -> Any | None:
    """Retrieve a cached value by key."""
    namespaced = _build_key(CACHE_PREFIX, key, label="cache key")
    return await _get_json(namespaced, client=client)


async def cache_delete(
    key: str,
    client: Redis | None = None,
) -> bool:
    """Invalidate a cached entry by key."""
    namespaced = _build_key(CACHE_PREFIX, key, label="cache key")
    return await _delete_key(namespaced, client=client)


# ---------------------------------------------------------------------------
# Job queue helpers
# ---------------------------------------------------------------------------


async def enqueue_job(
    queue_name: str,
    payload: dict[str, Any],
    client: Redis | None = None,
) -> int:
    """Push a background job payload onto a FIFO Redis list queue."""
    key = _build_key(QUEUE_PREFIX, queue_name, label="queue_name")
    target = client or redis_client
    return int(await target.rpush(key, json.dumps(payload)))


async def dequeue_job(
    queue_name: str,
    timeout: int = 0,
    client: Redis | None = None,
) -> dict[str, Any] | None:
    """Pop the next job from a FIFO Redis list queue (blocking if timeout > 0)."""
    if timeout < 0:
        raise ValueError("timeout must be non-negative")
    key = _build_key(QUEUE_PREFIX, queue_name, label="queue_name")
    target = client or redis_client
    if timeout > 0:
        item = await target.blpop([key], timeout=timeout)
        if not item:
            return None
        raw = item[1]
    else:
        raw = await target.lpop(key)
        if raw is None:
            return None
    data = json.loads(raw)
    return data if isinstance(data, dict) else None


async def get_queue_length(
    queue_name: str,
    client: Redis | None = None,
) -> int:
    """Return the number of pending jobs in a Redis queue."""
    key = _build_key(QUEUE_PREFIX, queue_name, label="queue_name")
    target = client or redis_client
    return int(await target.llen(key))


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------


async def check_redis_health(client: Redis | None = None) -> dict[str, Any]:
    """Verify Redis connectivity via PING and report configured namespaces."""
    target = client or redis_client
    try:
        pong = await target.ping()
        return {
            "status": "ok" if pong else "error",
            "namespaces": list(REDIS_NAMESPACES),
        }
    except Exception as exc:
        logger.warning("Redis health check failed: %s", exc)
        return {
            "status": "error",
            "namespaces": list(REDIS_NAMESPACES),
            "error": str(exc),
        }
