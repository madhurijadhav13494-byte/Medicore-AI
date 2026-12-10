from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.main import app


@pytest.fixture(autouse=True)
def clear_settings_cache() -> None:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_default_settings_load_without_external_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ENVIRONMENT",
        "SECRET_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    settings = Settings()
    assert settings.app_name == "MediCore AI"
    assert settings.environment == "development"
    assert settings.get_api_key() is None
    assert settings.has_ai_credentials() is False


def test_secret_values_are_masked_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value-12345")
    monkeypatch.setenv("SECRET_KEY", "super-secret-signing-key-value-1234567890")

    settings = Settings()
    rendered = repr(settings)
    assert "sk-test-secret-value-12345" not in rendered
    assert "super-secret-signing-key-value-1234567890" not in rendered
    assert settings.get_api_key("openai") == "sk-test-secret-value-12345"
    assert settings.has_ai_credentials() is True


def test_file_based_secret_loading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret_file = tmp_path / "openai_key.txt"
    secret_file.write_text("sk-from-secret-file\n", encoding="utf-8")

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(secret_file))

    settings = Settings()
    assert settings.get_api_key("openai") == "sk-from-secret-file"


def test_missing_secret_file_raises_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_FILE", str(tmp_path / "does-not-exist.txt"))

    with pytest.raises(ValidationError):
        Settings()


def test_production_requires_strong_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)

    with pytest.raises(ValidationError):
        Settings()

    monkeypatch.setenv("SECRET_KEY", "prod-strong-secret-key-with-more-than-32-chars")
    settings = Settings()
    assert settings.environment == "production"


def test_info_endpoint_exposes_metadata_not_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-never-leak-this")
    monkeypatch.setenv("ENVIRONMENT", "staging")
    get_settings.cache_clear()

    client = TestClient(app)
    response = client.get("/api/v1/info")
    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "MediCore AI"
    assert payload["environment"] == "staging"
    assert payload["ai_configured"] is True
    assert "sk-never-leak-this" not in response.text
