from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Column, MetaData, String, Table, select

from app.core.tenancy import (
    TenantContext,
    TenantContextError,
    TenantIsolationError,
    assert_resource_tenant,
    bind_session_tenant,
    get_current_tenant,
    get_tenant_context,
    require_current_tenant,
    resolve_tenant_context,
    scope_query_to_tenant,
    tenant_scope,
    validate_hospital_id,
)


def test_validate_hospital_id_rejects_invalid_values() -> None:
    assert validate_hospital_id("  hosp-001  ") == "hosp-001"
    for invalid in ("", "   ", "../etc", "hosp/1", "hosp\\1", "a..b"):
        with pytest.raises(TenantContextError):
            validate_hospital_id(invalid)


def test_tenant_scope_binds_and_resets_context() -> None:
    assert get_current_tenant() is None
    with pytest.raises(TenantContextError):
        require_current_tenant()

    with tenant_scope("hosp-alpha") as ctx:
        assert ctx.hospital_id == "hosp-alpha"
        assert require_current_tenant().hospital_id == "hosp-alpha"

    assert get_current_tenant() is None


def test_resolve_tenant_context_prevents_cross_tenant_spoofing() -> None:
    with pytest.raises(TenantIsolationError):
        resolve_tenant_context(
            token_hospital_id="hosp-a",
            header_hospital_id="hosp-b",
            is_super_admin=False,
        )

    super_ctx = resolve_tenant_context(
        token_hospital_id="hosp-a",
        header_hospital_id="hosp-b",
        is_super_admin=True,
    )
    assert super_ctx.hospital_id == "hosp-b"
    assert super_ctx.source == "header"
    assert super_ctx.is_super_admin is True


def test_scope_query_to_tenant_and_assert_resource_tenant() -> None:
    metadata = MetaData()
    patients_table = Table(
        "patients",
        metadata,
        Column("id", String, primary_key=True),
        Column("hospital_id", String, nullable=False),
    )

    class PatientModel:
        hospital_id = patients_table.c.hospital_id

    with tenant_scope("hosp-1"):
        stmt = scope_query_to_tenant(select(patients_table), PatientModel)
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        assert "patients.hospital_id = 'hosp-1'" in compiled

        assert_resource_tenant("hosp-1")
        with pytest.raises(TenantIsolationError):
            assert_resource_tenant("hosp-2")

    class NoTenantModel:
        pass

    with pytest.raises(TenantIsolationError):
        scope_query_to_tenant(select(patients_table), NoTenantModel, hospital_id="hosp-1")


@pytest.mark.asyncio
async def test_bind_session_tenant_executes_rls_set_config() -> None:
    session = SimpleNamespace(execute=AsyncMock())
    resolved = await bind_session_tenant(session, "hosp-rls-1")
    assert resolved == "hosp-rls-1"
    session.execute.assert_awaited_once()
    call_args = session.execute.call_args
    assert "set_config('app.current_hospital_id'" in str(call_args.args[0])
    assert call_args.args[1] == {"hospital_id": "hosp-rls-1"}


def test_get_tenant_context_fastapi_dependency() -> None:
    test_app = FastAPI()

    @test_app.get("/scoped")
    async def scoped_route(
        ctx: TenantContext = Depends(get_tenant_context),  # noqa: B008
    ) -> dict[str, str]:
        return {"hospital_id": ctx.hospital_id, "source": ctx.source}

    client = TestClient(test_app)
    missing = client.get("/scoped")
    assert missing.status_code == 400

    ok = client.get("/scoped", headers={"X-Hospital-ID": "hosp-demo"})
    assert ok.status_code == 200
    assert ok.json() == {"hospital_id": "hosp-demo", "source": "header"}
