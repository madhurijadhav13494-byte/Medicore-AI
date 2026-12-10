import asyncio
import logging
from pathlib import PurePosixPath
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

TENANT_PREFIX_ROOT = "tenants"


def _validate_hospital_id(hospital_id: str) -> str:
    """Validate and normalize a tenant hospital identifier."""
    normalized = hospital_id.strip()
    if not normalized:
        raise ValueError("hospital_id must not be empty")
    if "/" in normalized or "\\" in normalized or ".." in normalized:
        raise ValueError("hospital_id contains invalid path characters")
    return normalized


def build_tenant_prefix(hospital_id: str) -> str:
    """Return the S3 key prefix scoped to a single hospital tenant."""
    normalized = _validate_hospital_id(hospital_id)
    return f"{TENANT_PREFIX_ROOT}/{normalized}/"


def build_tenant_object_key(hospital_id: str, object_key: str) -> str:
    """Build a validated tenant-scoped S3 object key preventing path traversal."""
    prefix = build_tenant_prefix(hospital_id)
    raw = object_key.strip().lstrip("/")
    if not raw:
        raise ValueError("object_key must not be empty")
    if "\\" in raw:
        raise ValueError("object_key must not contain backslashes")
    parts = PurePosixPath(raw).parts
    if any(part in ("..", "") for part in parts):
        raise ValueError("object_key must not contain path traversal segments")
    return f"{prefix}{raw}"


def build_encryption_params(settings: Settings | None = None) -> dict[str, str]:
    """Return server-side encryption headers for S3 object writes."""
    cfg = settings or get_settings()
    params: dict[str, str] = {"ServerSideEncryption": cfg.s3_encryption_algorithm}
    if cfg.s3_encryption_algorithm == "aws:kms" and cfg.s3_kms_key_id:
        params["SSEKMSKeyId"] = cfg.s3_kms_key_id
    return params


def create_s3_client(
    settings: Settings | None = None,
    *,
    endpoint_url: str | None = None,
    access_key_id: str | None = None,
    secret_access_key: str | None = None,
    region_name: str | None = None,
    use_ssl: bool | None = None,
) -> Any:
    """Create a configured S3-compatible boto3 client using SigV4 path-style addressing."""
    cfg = settings or get_settings()
    resolved_endpoint = endpoint_url if endpoint_url is not None else cfg.s3_endpoint_url
    resolved_access_key = (
        access_key_id
        if access_key_id is not None
        else (cfg.s3_access_key_id.get_secret_value() if cfg.s3_access_key_id else None)
    )
    resolved_secret_key = (
        secret_access_key
        if secret_access_key is not None
        else (cfg.s3_secret_access_key.get_secret_value() if cfg.s3_secret_access_key else None)
    )
    resolved_region = region_name or cfg.s3_region
    resolved_ssl = cfg.s3_use_ssl if use_ssl is None else use_ssl

    client_config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        connect_timeout=2,
        read_timeout=5,
        retries={"max_attempts": 2},
    )
    return boto3.client(
        "s3",
        endpoint_url=resolved_endpoint,
        aws_access_key_id=resolved_access_key,
        aws_secret_access_key=resolved_secret_key,
        region_name=resolved_region,
        use_ssl=resolved_ssl,
        config=client_config,
    )


def _ensure_bucket_sync(client: Any, bucket_name: str, region: str) -> None:
    """Ensure the target S3 bucket exists, creating it if missing."""
    try:
        client.head_bucket(Bucket=bucket_name)
    except ClientError as exc:
        error_code = str(exc.response.get("Error", {}).get("Code", ""))
        if error_code not in {"404", "NoSuchBucket", "NotFound"}:
            raise
        if region and region != "us-east-1":
            client.create_bucket(
                Bucket=bucket_name,
                CreateBucketConfiguration={"LocationConstraint": region},
            )
        else:
            client.create_bucket(Bucket=bucket_name)


async def ensure_bucket_exists(
    *,
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Verify the configured S3 bucket exists or create it."""
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    s3 = client or create_s3_client(cfg)
    await asyncio.to_thread(_ensure_bucket_sync, s3, target_bucket, cfg.s3_region)
    return target_bucket


async def upload_tenant_object(
    hospital_id: str,
    object_key: str,
    data: bytes,
    *,
    content_type: str = "application/octet-stream",
    metadata: dict[str, str] | None = None,
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Upload bytes to a tenant-scoped S3 key with server-side encryption."""
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    scoped_key = build_tenant_object_key(hospital_id, object_key)
    s3 = client or create_s3_client(cfg)

    put_kwargs: dict[str, Any] = {
        "Bucket": target_bucket,
        "Key": scoped_key,
        "Body": data,
        "ContentType": content_type,
        **build_encryption_params(cfg),
    }
    if metadata:
        put_kwargs["Metadata"] = metadata

    await asyncio.to_thread(s3.put_object, **put_kwargs)
    return scoped_key


async def download_tenant_object(
    hospital_id: str,
    object_key: str,
    *,
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> bytes:
    """Download object bytes from a tenant-scoped S3 key."""
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    scoped_key = build_tenant_object_key(hospital_id, object_key)
    s3 = client or create_s3_client(cfg)

    def _get() -> bytes:
        response = s3.get_object(Bucket=target_bucket, Key=scoped_key)
        return response["Body"].read()

    return await asyncio.to_thread(_get)


async def delete_tenant_object(
    hospital_id: str,
    object_key: str,
    *,
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> None:
    """Delete an object at a tenant-scoped S3 key."""
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    scoped_key = build_tenant_object_key(hospital_id, object_key)
    s3 = client or create_s3_client(cfg)
    await asyncio.to_thread(s3.delete_object, Bucket=target_bucket, Key=scoped_key)


async def list_tenant_objects(
    hospital_id: str,
    prefix: str = "",
    *,
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> list[str]:
    """List S3 object keys scoped to a hospital tenant and optional sub-prefix."""
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    if prefix.strip():
        scoped_prefix = build_tenant_object_key(hospital_id, prefix)
    else:
        scoped_prefix = build_tenant_prefix(hospital_id)
    s3 = client or create_s3_client(cfg)

    def _list() -> list[str]:
        response = s3.list_objects_v2(Bucket=target_bucket, Prefix=scoped_prefix)
        contents = response.get("Contents", [])
        return [str(item["Key"]) for item in contents if "Key" in item]

    return await asyncio.to_thread(_list)


async def generate_presigned_url(
    hospital_id: str,
    object_key: str,
    *,
    expires_in: int = 900,
    client_method: str = "get_object",
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Generate a presigned URL scoped to a hospital tenant's S3 object."""
    if expires_in <= 0:
        raise ValueError("expires_in must be positive")
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    scoped_key = build_tenant_object_key(hospital_id, object_key)
    s3 = client or create_s3_client(cfg)

    params: dict[str, Any] = {"Bucket": target_bucket, "Key": scoped_key}
    if client_method == "put_object":
        params.update(build_encryption_params(cfg))

    return await asyncio.to_thread(
        s3.generate_presigned_url,
        ClientMethod=client_method,
        Params=params,
        ExpiresIn=expires_in,
    )


async def check_storage_health(
    *,
    client: Any | None = None,
    bucket_name: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Verify S3-compatible object storage connectivity and bucket availability."""
    cfg = settings or get_settings()
    target_bucket = bucket_name or cfg.s3_bucket_name
    if (
        client is None
        and not cfg.s3_endpoint_url
        and cfg.s3_access_key_id is None
        and cfg.s3_secret_access_key is None
    ):
        return {
            "status": "error",
            "bucket": target_bucket,
            "encryption": cfg.s3_encryption_algorithm,
            "error": "S3 storage endpoint or credentials not configured",
        }

    try:
        await ensure_bucket_exists(client=client, bucket_name=target_bucket, settings=cfg)
        return {
            "status": "ok",
            "bucket": target_bucket,
            "encryption": cfg.s3_encryption_algorithm,
        }
    except Exception as exc:
        logger.warning("S3 storage health check failed: %s", exc)
        return {
            "status": "error",
            "bucket": target_bucket,
            "encryption": cfg.s3_encryption_algorithm,
            "error": str(exc),
        }
