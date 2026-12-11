from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "medicore-backend"
    assert payload["version"] == "1.0"


def test_api_health_endpoint() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == "1.0"


def test_service_info_endpoint() -> None:
    response = client.get("/api/v1/info")
    assert response.status_code == 200
    assert response.json()["name"] == "MediCore AI"
