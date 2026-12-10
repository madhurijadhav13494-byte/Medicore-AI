"""Unit tests for HOSPITALS, USERS, USER_SESSIONS, and AUDIT_LOGS SQLAlchemy models."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.core.security import Role
from app.db.base import Base
from app.main import app
from app.modules.auth import (
    AuditLog,
    AuditOutcome,
    Hospital,
    HospitalStatus,
    User,
    UserSession,
    UserStatus,
)


def test_auth_tables_registered_in_base_metadata() -> None:
    expected_tables = {"hospitals", "users", "user_sessions", "audit_logs"}
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))


def test_hospital_model_columns_consent_and_retention_fields() -> None:
    table = Hospital.__table__
    expected_columns = {
        "id",
        "name",
        "slug",
        "status",
        "consent_policy_version",
        "data_retention_days",
        "timezone",
        "created_at",
        "updated_at",
    }
    assert expected_columns.issubset(set(table.columns.keys()))
    assert table.c.id.primary_key is True
    assert table.c.slug.unique is True
    assert table.c.consent_policy_version.nullable is False
    assert table.c.data_retention_days.nullable is False
    assert table.c.timezone.nullable is False

    check_sql = [
        str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)
    ]
    assert any("data_retention_days > 0" in sql for sql in check_sql)
    assert any(HospitalStatus.ACTIVE.value in sql for sql in check_sql)


def test_user_model_columns_roles_and_tenant_constraints() -> None:
    table = User.__table__
    expected_columns = {
        "id",
        "hospital_id",
        "email",
        "password_hash",
        "role",
        "full_name",
        "phone",
        "is_verified",
        "status",
        "password_reset_token_hash",
        "password_reset_expires_at",
        "created_at",
        "updated_at",
    }
    assert expected_columns.issubset(set(table.columns.keys()))
    assert table.c.hospital_id.nullable is True
    assert table.c.email.unique is True
    assert table.c.is_verified.nullable is False

    fk_targets = {fk.column.table.name for fk in table.foreign_keys}
    assert fk_targets == {"hospitals"}

    check_sql = [
        str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)
    ]
    assert any("hospital_id IS NOT NULL" in sql for sql in check_sql)
    for role in Role:
        assert any(role.value in sql for sql in check_sql)
    for status in UserStatus:
        assert any(status.value in sql for sql in check_sql)


def test_user_session_model_columns_and_foreign_keys() -> None:
    table = UserSession.__table__
    expected_columns = {
        "id",
        "user_id",
        "hospital_id",
        "refresh_token_hash",
        "device_metadata",
        "expires_at",
        "revoked_at",
        "created_at",
    }
    assert expected_columns.issubset(set(table.columns.keys()))
    assert table.c.user_id.nullable is False
    assert table.c.hospital_id.nullable is True
    assert table.c.refresh_token_hash.index is True
    assert table.c.revoked_at.nullable is True

    fk_targets = {fk.column.table.name for fk in table.foreign_keys}
    assert fk_targets == {"users", "hospitals"}


def test_audit_log_model_columns_and_constraints() -> None:
    table = AuditLog.__table__
    expected_columns = {
        "id",
        "hospital_id",
        "actor_user_id",
        "actor_role",
        "action",
        "resource_type",
        "resource_id",
        "outcome",
        "details",
        "occurred_at",
    }
    assert expected_columns.issubset(set(table.columns.keys()))
    assert table.c.hospital_id.nullable is True
    assert table.c.actor_user_id.nullable is True
    assert table.c.action.nullable is False
    assert table.c.resource_type.nullable is False
    assert table.c.outcome.nullable is False
    assert table.c.occurred_at.nullable is False

    fk_targets = {fk.column.table.name for fk in table.foreign_keys}
    assert fk_targets == {"hospitals", "users"}

    check_sql = [
        str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)
    ]
    for outcome in AuditOutcome:
        assert any(outcome.value in sql for sql in check_sql)


def test_models_compile_to_postgresql_ddl_with_jsonb_and_timestamptz() -> None:
    pg_dialect = postgresql.dialect()
    for model in (Hospital, User, UserSession, AuditLog):
        ddl = str(CreateTable(model.__table__).compile(dialect=pg_dialect))
        assert f"CREATE TABLE {model.__tablename__}" in ddl
        assert "UUID" in ddl
        assert "TIMESTAMP WITH TIME ZONE" in ddl

    session_ddl = str(CreateTable(UserSession.__table__).compile(dialect=pg_dialect))
    audit_ddl = str(CreateTable(AuditLog.__table__).compile(dialect=pg_dialect))
    assert "JSONB" in session_ddl
    assert "JSONB" in audit_ddl


def test_status_endpoint_reports_registered_auth_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    foundation = response.json()["foundation"]
    assert set(foundation["registered_models"]) >= {
        "audit_logs",
        "hospitals",
        "user_sessions",
        "users",
    }
