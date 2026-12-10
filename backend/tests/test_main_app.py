from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app, create_app


def test_openapi_and_swagger_docs_are_available() -> None:
    client = TestClient(app)

    openapi_resp = client.get("/api/openapi.json")
    assert openapi_resp.status_code == 200
    schema = openapi_resp.json()
    assert schema["info"]["title"] == "MediCore AI API"
    assert "/health" in schema["paths"]
    assert "/api/v1/status" in schema["paths"]

    docs_resp = client.get("/api/docs")
    assert docs_resp.status_code == 200
    assert "Swagger UI" in docs_resp.text

    redoc_resp = client.get("/api/redoc")
    assert redoc_resp.status_code == 200


def test_global_http_exception_handler_returns_structured_envelope() -> None:
    test_app = create_app()

    @test_app.get("/_test/forbidden")
    async def raise_forbidden() -> None:
        raise HTTPException(status_code=403, detail="Tenant access denied")

    client = TestClient(test_app)
    resp = client.get("/_test/forbidden", headers={"X-Request-ID": "req-err-403"})
    assert resp.status_code == 403
    body = resp.json()
    assert body["detail"] == "Tenant access denied"
    assert body["error"]["code"] == "http_403"
    assert body["error"]["status_code"] == 403
    assert body["error"]["request_id"] == "req-err-403"


def test_global_not_found_handler_returns_structured_envelope() -> None:
    client = TestClient(app)
    resp = client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "req-err-404"})
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "http_404"
    assert body["error"]["request_id"] == "req-err-404"


def test_global_validation_exception_handler_returns_422_envelope() -> None:
    test_app = create_app()

    @test_app.get("/_test/items/{item_id}")
    async def read_item(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    client = TestClient(test_app)
    resp = client.get("/_test/items/not-an-int", headers={"X-Request-ID": "req-err-422"})
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["status_code"] == 422
    assert body["error"]["request_id"] == "req-err-422"
    assert isinstance(body["error"]["details"], list)
    assert len(body["error"]["details"]) >= 1


def test_global_unhandled_exception_handler_masks_internal_details() -> None:
    test_app = create_app()

    @test_app.get("/_test/crash")
    async def crash() -> None:
        raise RuntimeError("sensitive database password leaked")

    client = TestClient(test_app, raise_server_exceptions=False)
    resp = client.get("/_test/crash", headers={"X-Request-ID": "req-err-500"})
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"]["code"] == "internal_server_error"
    assert body["error"]["status_code"] == 500
    assert body["error"]["request_id"] == "req-err-500"
    assert "sensitive database password leaked" not in resp.text
