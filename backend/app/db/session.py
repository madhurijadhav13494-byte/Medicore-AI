import logging
from collections.abc import AsyncIterator
from typing import Any

from pgvector.asyncpg import register_vector
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def _register_pgvector_on_connect(dbapi_connection: Any, _connection_record: Any) -> None:
    """Register pgvector codec on newly opened asyncpg connections."""
    if not hasattr(dbapi_connection, "run_async"):
        return

    async def _register(conn: Any) -> None:
        try:
            await register_vector(conn)
        except ValueError as exc:
            # Allow engine startup if the vector extension has not been created yet.
            logger.warning("pgvector type registration skipped: %s", exc)

    dbapi_connection.run_async(_register)


def create_db_engine(
    database_url: str | None = None,
    *,
    echo: bool | None = None,
    pool_size: int = 10,
    max_overflow: int = 20,
) -> AsyncEngine:
    """Create a configured async SQLAlchemy PostgreSQL engine with pgvector support."""
    settings = get_settings()
    url = database_url or settings.database_url.get_secret_value()
    use_echo = settings.debug if echo is None else echo

    db_engine = create_async_engine(
        url,
        echo=use_echo,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )
    event.listen(db_engine.sync_engine, "connect", _register_pgvector_on_connect)
    return db_engine


def create_session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the given engine."""
    return async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )


engine: AsyncEngine = create_db_engine()
AsyncSessionLocal: async_sessionmaker[AsyncSession] = create_session_factory(engine)


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield an async database session for FastAPI request handlers."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def set_tenant_context(session: AsyncSession, hospital_id: str) -> None:
    """Set transaction-local hospital tenant context for PostgreSQL RLS enforcement."""
    normalized = hospital_id.strip()
    if not normalized:
        raise ValueError("hospital_id must not be empty")
    await session.execute(
        text("SELECT set_config('app.current_hospital_id', :hospital_id, true)"),
        {"hospital_id": normalized},
    )


async def check_database_health(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, Any]:
    """Verify PostgreSQL connectivity and pgvector extension availability."""
    factory = session_factory or AsyncSessionLocal
    try:
        async with factory() as session:
            await session.execute(text("SELECT 1"))
            result = await session.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            pgvector_version = result.scalar_one_or_none()
        return {
            "status": "ok",
            "dialect": "postgresql+asyncpg",
            "pgvector_enabled": pgvector_version is not None,
            "pgvector_version": pgvector_version,
        }
    except Exception as exc:
        logger.warning("Database health check failed: %s", exc)
        return {
            "status": "error",
            "dialect": "postgresql+asyncpg",
            "pgvector_enabled": False,
            "pgvector_version": None,
            "error": str(exc),
        }


async def check_migration_status(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, Any]:
    """Return the current Alembic migration revision recorded in the database."""
    factory = session_factory or AsyncSessionLocal
    try:
        async with factory() as session:
            result = await session.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            )
            revision = result.scalar_one_or_none()
        return {
            "status": "ok" if revision else "pending",
            "current_revision": revision,
        }
    except Exception as exc:
        logger.warning("Migration status check failed: %s", exc)
        return {
            "status": "error",
            "current_revision": None,
            "error": str(exc),
        }


async def dispose_engine() -> None:
    """Dispose the module-level SQLAlchemy async engine."""
    await engine.dispose()
