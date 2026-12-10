from io import BytesIO
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db import storage as db_storage
from app.main import app


def test_build_tenant_prefix_and_object_key() -> None:
    assert db_storage.build_tenant_prefix("hosp-123") == "tenants/hosp-123/"
    assert (
        db_storage.build_tenant_object_key("hosp-123", "/reports/lab-1.pdf")
        == "tenants/hosp-123/reports/lab-1.pdf"
    )


@pytest.mark.parametrize("bad_hospital_id", ["", "   ", "hosp/1", "hosp\\1", "../other"])
def test_build_tenant_prefix_rejects_invalid_hospital_id(bad_hospital_id: str) -> None:
    with pytest.raises(ValueError):
        db_storage.build_tenant_prefix(bad_hospital_id)


@pytest.mark.parametrize("bad_key", ["", "   ", "/", "../secret.pdf", "a/../b.pdf", "a\\b.pdf"])
def test_build_tenant_object_key_rejects_traversal(bad_key: str) -> None:
    with pytest.raises(ValueError):
        db_storage.build_tenant_object_key("hosp-123", bad_key)


def test_build_encryption_params_aes256_and_kms() -> None:
    aes_settings = Settings()
    assert db_storage.build_encryption_params(aes_settings) == {
        "ServerSideEncryption": "AES256"
    }

    kms_settings = Settings(s3_encryption_algorithm="aws:kms", s3_kms_key_id="kms-key-abc")
    assert db_storage.build_encryption_params(kms_settings) == {
        "ServerSideEncryption": "aws:kms",
        "SSEKMSKeyId": "kms-key-abc",
    }


async def test_tenant_object_crud_and_presigned_url() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": BytesIO(b"patient-lab-data")}
    mock_s3.list_objects_v2.return_value = {
        "Contents": [
            {"Key": "tenants/hosp-1/labs/cbc.pdf"},
            {"Key": "tenants/hosp-1/labs/cmp.pdf"},
        ]
    }
    mock_s3.generate_presigned_url.return_value = "https://minio.local/presigned"

    settings = Settings(s3_bucket_name="medicore-test", s3_encryption_algorithm="AES256")

    key = await db_storage.upload_tenant_object(
        "hosp-1",
        "labs/cbc.pdf",
        b"patient-lab-data",
        content_type="application/pdf",
        metadata={"document-type": "lab"},
        client=mock_s3,
        settings=settings,
    )
    assert key == "tenants/hosp-1/labs/cbc.pdf"
    mock_s3.put_object.assert_called_once_with(
        Bucket="medicore-test",
        Key="tenants/hosp-1/labs/cbc.pdf",
        Body=b"patient-lab-data",
        ContentType="application/pdf",
        ServerSideEncryption="AES256",
        Metadata={"document-type": "lab"},
    )

    downloaded = await db_storage.download_tenant_object(
        "hosp-1",
        "labs/cbc.pdf",
        client=mock_s3,
        settings=settings,
    )
    assert downloaded == b"patient-lab-data"

    listed = await db_storage.list_tenant_objects(
        "hosp-1",
        "labs/",
        client=mock_s3,
        settings=settings,
    )
    assert listed == [
        "tenants/hosp-1/labs/cbc.pdf",
        "tenants/hosp-1/labs/cmp.pdf",
    ]
    mock_s3.list_objects_v2.assert_called_once_with(
        Bucket="medicore-test",
        Prefix="tenants/hosp-1/labs/",
    )

    url = await db_storage.generate_presigned_url(
        "hosp-1",
        "labs/cbc.pdf",
        expires_in=300,
        client_method="put_object",
        client=mock_s3,
        settings=settings,
    )
    assert url == "https://minio.local/presigned"
    mock_s3.generate_presigned_url.assert_called_once_with(
        ClientMethod="put_object",
        Params={
            "Bucket": "medicore-test",
            "Key": "tenants/hosp-1/labs/cbc.pdf",
            "ServerSideEncryption": "AES256",
        },
        ExpiresIn=300,
    )

    await db_storage.delete_tenant_object(
        "hosp-1",
        "labs/cbc.pdf",
        client=mock_s3,
        settings=settings,
    )
    mock_s3.delete_object.assert_called_once_with(
        Bucket="medicore-test",
        Key="tenants/hosp-1/labs/cbc.pdf",
    )


async def test_ensure_bucket_exists_creates_when_missing() -> None:
    mock_s3 = MagicMock()
    mock_s3.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}},
        "HeadBucket",
    )
    settings = Settings(s3_bucket_name="medicore-docs", s3_region="us-east-1")

    bucket = await db_storage.ensure_bucket_exists(client=mock_s3, settings=settings)
    assert bucket == "medicore-docs"
    mock_s3.create_bucket.assert_called_once_with(Bucket="medicore-docs")


async def test_check_storage_health_states() -> None:
    unconfigured = Settings(s3_endpoint_url=None, s3_access_key_id=None, s3_secret_access_key=None)
    unconfigured_result = await db_storage.check_storage_health(settings=unconfigured)
    assert unconfigured_result["status"] == "error"

    healthy_s3 = MagicMock()
    configured = Settings(
        s3_endpoint_url="http://minio:9000",
        s3_bucket_name="medicore-documents",
        s3_encryption_algorithm="AES256",
    )
    ok_result = await db_storage.check_storage_health(client=healthy_s3, settings=configured)
    assert ok_result == {
        "status": "ok",
        "bucket": "medicore-documents",
        "encryption": "AES256",
    }

    failing_s3 = MagicMock()
    failing_s3.head_bucket.side_effect = RuntimeError("connection refused")
    err_result = await db_storage.check_storage_health(client=failing_s3, settings=configured)
    assert err_result["status"] == "error"
    assert "connection refused" in err_result["error"]


def test_status_endpoint_includes_storage_field(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok_db() -> dict[str, object]:
        return {"status": "ok", "dialect": "postgresql", "pgvector_enabled": True}

    async def ok_mig() -> dict[str, object]:
        return {"status": "ok", "current_revision": "0001_enable_pgvector"}

    async def ok_cache() -> dict[str, object]:
        return {"status": "ok", "namespaces": ["session", "cache", "queue"]}

    async def ok_storage(**_kwargs: object) -> dict[str, object]:
        return {"status": "ok", "bucket": "medicore-documents", "encryption": "AES256"}

    async def ok_worker(**_kwargs: object) -> dict[str, object]:
        return {"status": "ok", "backend": "arq", "queue_name": "medicore:queue:arq"}

    monkeypatch.setattr("app.main.check_database_health", ok_db)
    monkeypatch.setattr("app.main.check_migration_status", ok_mig)
    monkeypatch.setattr("app.main.check_redis_health", ok_cache)
    monkeypatch.setattr("app.main.check_storage_health", ok_storage)
    monkeypatch.setattr("app.main.check_worker_health", ok_worker)

    client = TestClient(app)
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["storage"] == {
        "status": "ok",
        "bucket": "medicore-documents",
        "encryption": "AES256",
    }
