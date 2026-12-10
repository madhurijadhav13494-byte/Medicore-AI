import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from alembic import command
from app.db.base import Base

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_ENV = BACKEND_DIR / "alembic" / "env.py"


def test_alembic_script_directory_has_pgvector_head() -> None:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0001_enable_pgvector"]


def test_alembic_offline_sql_enables_pgvector(capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+asyncpg://medicore:medicore@localhost:5432/medicore",
    )

    command.upgrade(cfg, "head", sql=True)
    sql_text = capsys.readouterr().out
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql_text
    assert "0001_enable_pgvector" in sql_text


async def test_ensure_pgvector_extension_executes_for_postgresql(monkeypatch) -> None:
    mock_context = MagicMock()
    mock_context.config = Config(str(ALEMBIC_INI))
    mock_context.is_offline_mode.return_value = True
    monkeypatch.setattr("alembic.context.config", mock_context.config, raising=False)
    monkeypatch.setattr("alembic.context.is_offline_mode", lambda: True, raising=False)
    monkeypatch.setattr("alembic.context.configure", MagicMock(), raising=False)
    monkeypatch.setattr("alembic.context.begin_transaction", MagicMock(), raising=False)
    monkeypatch.setattr("alembic.context.run_migrations", MagicMock(), raising=False)

    spec = importlib.util.spec_from_file_location("alembic_env_test", ALEMBIC_ENV)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.target_metadata is Base.metadata

    pg_conn = AsyncMock()
    pg_conn.dialect = SimpleNamespace(name="postgresql")
    await module.ensure_pgvector_extension(pg_conn)
    pg_conn.execute.assert_awaited_once()
    executed_sql = str(pg_conn.execute.call_args.args[0])
    assert "CREATE EXTENSION IF NOT EXISTS vector" in executed_sql
    pg_conn.commit.assert_awaited_once()

    sqlite_conn = AsyncMock()
    sqlite_conn.dialect = SimpleNamespace(name="sqlite")
    await module.ensure_pgvector_extension(sqlite_conn)
    sqlite_conn.execute.assert_not_awaited()
