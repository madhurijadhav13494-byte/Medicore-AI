import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_SECRET_KEY = "dev-insecure-secret-key-change-in-production"
EnvironmentType = Literal["development", "staging", "production", "test"]


def _read_secret_file(file_path: str) -> str:
    """Read and strip a secret value from a mounted secret file."""
    path = Path(file_path)
    if not path.is_file():
        raise ValueError(f"Secret file does not exist: {file_path}")
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Secret file is empty: {file_path}")
    return content


class Settings(BaseSettings):
    """Application environment settings and secure credential configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "MediCore AI"
    app_version: str = "0.1.0"
    environment: EnvironmentType = "development"
    debug: bool = False
    port: int = Field(default=8000, ge=1, le=65535)
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_json: bool = True

    # Infrastructure connections
    database_url: SecretStr = Field(
        default=SecretStr(
            "postgresql+asyncpg://medicore:medicore_dev_password@localhost:5432/medicore"
        )
    )
    redis_url: SecretStr = Field(default=SecretStr("redis://localhost:6379/0"))

    # Background worker & retry queue (ARQ)
    worker_queue_name: str = "medicore:queue:arq"
    worker_max_tries: int = Field(default=3, ge=1, le=20)
    worker_retry_delay_seconds: int = Field(default=5, ge=1)
    worker_job_timeout_seconds: int = Field(default=300, ge=10)
    worker_heartbeat_ttl_seconds: int = Field(default=45, ge=10)

    # S3-compatible object storage
    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket_name: str = "medicore-documents"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_use_ssl: bool = True
    s3_encryption_algorithm: Literal["AES256", "aws:kms"] = "AES256"
    s3_kms_key_id: str | None = None

    # Security & API credentials
    secret_key: SecretStr = Field(default=SecretStr(DEFAULT_DEV_SECRET_KEY))
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, ge=1)
    jwt_refresh_token_expire_days: int = Field(default=7, ge=1)
    llm_provider: Literal["openai", "anthropic", "google"] = "openai"
    llm_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None

    @field_validator("environment", mode="before")
    @classmethod
    def normalize_environment(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("llm_provider", mode="before")
    @classmethod
    def normalize_llm_provider(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @model_validator(mode="before")
    @classmethod
    def load_file_secrets(cls, data: object) -> object:
        """Load credentials from `<ENV_VAR>_FILE` paths when present."""
        if not isinstance(data, dict):
            return data

        updated = dict(data)
        secret_fields = (
            "database_url",
            "redis_url",
            "s3_access_key_id",
            "s3_secret_access_key",
            "secret_key",
            "openai_api_key",
            "anthropic_api_key",
            "google_api_key",
        )
        for field_name in secret_fields:
            file_env_var = f"{field_name.upper()}_FILE"
            file_path = os.getenv(file_env_var)
            if file_path and field_name not in updated and os.getenv(field_name.upper()) is None:
                updated[field_name] = _read_secret_file(file_path)
        return updated

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        """Enforce non-default secret key in production deployments."""
        if self.environment == "production":
            key_value = self.secret_key.get_secret_value()
            if key_value == DEFAULT_DEV_SECRET_KEY or len(key_value) < 32:
                raise ValueError(
                    "SECRET_KEY must be set to a strong value (>= 32 chars) in production"
                )
        return self

    def get_api_key(self, provider: str | None = None) -> str | None:
        """Return the raw API key for the requested or active LLM provider."""
        target = (provider or self.llm_provider).strip().lower()
        key_map: dict[str, SecretStr | None] = {
            "openai": self.openai_api_key,
            "anthropic": self.anthropic_api_key,
            "google": self.google_api_key,
        }
        secret = key_map.get(target)
        if secret is None:
            return None
        value = secret.get_secret_value().strip()
        return value or None

    def has_ai_credentials(self) -> bool:
        """Return True if at least one LLM provider API key is configured."""
        return any(
            self.get_api_key(provider) is not None
            for provider in ("openai", "anthropic", "google")
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
