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


def test_alembic_script_directory_has_staff_departments_head() -> None:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0003_patients_appointments_emr"]
    head_rev = script.get_revision("0003_patients_appointments_emr")
    assert head_rev is not None
    assert head_rev.down_revision == "0002_staff_departments"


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
    assert "0001_initial_foundation" in sql_text
    assert "CREATE TABLE hospitals" in sql_text
    assert "CREATE TABLE users" in sql_text
    assert "CREATE TABLE user_sessions" in sql_text
    assert "CREATE TABLE audit_logs" in sql_text
    assert "0002_staff_departments" in sql_text
    assert "CREATE TABLE departments" in sql_text
    assert "CREATE TABLE staff_profiles" in sql_text
    assert "CREATE TABLE doctor_schedules" in sql_text
    assert "CREATE TABLE staff_attendance" in sql_text
    assert "CREATE TABLE appointments" in sql_text
    assert "0003_patients_appointments_emr" in sql_text
    assert "CREATE TABLE patients" in sql_text
    assert "CREATE TABLE medical_documents" in sql_text
    assert "CREATE TABLE medical_records" in sql_text
    assert "CREATE TABLE medical_record_versions" in sql_text
    assert "CREATE TABLE prescriptions" in sql_text
    assert "prevent_audit_logs_mutation" in sql_text
    assert "BEFORE UPDATE OR DELETE ON audit_logs" in sql_text
    assert "BEFORE TRUNCATE ON audit_logs" in sql_text
    assert "ENABLE ROW LEVEL SECURITY" in sql_text


def test_alembic_offline_downgrade_removes_audit_triggers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+asyncpg://medicore:medicore@localhost:5432/medicore",
    )

    command.downgrade(cfg, "0001_initial_foundation:0001_enable_pgvector", sql=True)
    sql_text = capsys.readouterr().out
    assert "DROP TRIGGER IF EXISTS trg_audit_logs_no_truncate ON audit_logs" in sql_text
    assert "DROP TRIGGER IF EXISTS trg_audit_logs_no_update_delete ON audit_logs" in sql_text
    assert "DROP FUNCTION IF EXISTS prevent_audit_logs_mutation()" in sql_text
    assert "DROP TABLE audit_logs" in sql_text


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
