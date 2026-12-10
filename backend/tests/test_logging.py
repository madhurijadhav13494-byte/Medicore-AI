import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.logging import (
    JsonFormatter,
    bind_log_context,
    clear_log_context,
    get_metrics_registry,
    get_metrics_snapshot,
    measure_duration,
    register_error_hook,
    register_metric_hook,
    reset_log_context,
    sanitize_log_data,
    track_performance,
)
from app.main import app


@pytest.fixture(autouse=True)
def reset_observability_state() -> None:
    clear_log_context()
    get_metrics_registry().reset()
    yield
    clear_log_context()
    get_metrics_registry().reset()


def test_json_formatter_includes_context_and_redacts_secrets() -> None:
    formatter = JsonFormatter(service="medicore-backend", environment="test")
    tokens = bind_log_context(
        request_id="req-123",
        hospital_id="hosp-a",
        user_id="user-42",
    )
    try:
        record = logging.LogRecord(
            name="medicore.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=10,
            msg="User authenticated",
            args=(),
            exc_info=None,
        )
        record.password = "super-secret"
        record.nested = {"access_token": "tok-123", "safe": "ok"}

        parsed = json.loads(formatter.format(record))
        assert parsed["level"] == "INFO"
        assert parsed["message"] == "User authenticated"
        assert parsed["service"] == "medicore-backend"
        assert parsed["environment"] == "test"
        assert parsed["request_id"] == "req-123"
        assert parsed["hospital_id"] == "hosp-a"
        assert parsed["user_id"] == "user-42"
        assert parsed["extra"]["password"] == "[REDACTED]"
        assert parsed["extra"]["nested"]["access_token"] == "[REDACTED]"
        assert parsed["extra"]["nested"]["safe"] == "ok"
    finally:
        reset_log_context(tokens)


def test_sanitize_log_data_handles_lists_and_tuples() -> None:
    payload = [{"api_key": "abc", "name": "clinic"}, ("secret", {"token": "xyz"})]
    sanitized = sanitize_log_data(payload)
    assert sanitized[0]["api_key"] == "[REDACTED]"
    assert sanitized[0]["name"] == "clinic"
    assert sanitized[1][1]["token"] == "[REDACTED]"


@pytest.mark.asyncio
async def test_performance_hooks_and_metrics_snapshot() -> None:
    recorded_metrics: list[tuple[str, float, dict[str, object]]] = []
    recorded_errors: list[tuple[str, str, str | None]] = []

    register_metric_hook(lambda name, val, tags: recorded_metrics.append((name, val, tags)))
    register_error_hook(
        lambda err_type, comp, detail, _tags: recorded_errors.append((err_type, comp, detail))
    )

    with measure_duration("sync_op", hospital_id="hosp-1"):
        pass

    async with track_performance("async_op", hospital_id="hosp-1"):
        pass

    get_metrics_registry().record_error("ValueError", "worker", "bad input")

    snap = get_metrics_snapshot()
    assert snap["operation_counts"]["sync_op"] == 1
    assert snap["operation_counts"]["async_op"] == 1
    assert snap["error_count"] == 1
    assert snap["metric_hooks"] == 1
    assert snap["error_hooks"] == 1
    assert len(recorded_metrics) == 2
    assert recorded_errors == [("ValueError", "worker", "bad input")]


def test_request_logging_middleware_sets_correlation_headers() -> None:
    client = TestClient(app)
    response = client.get("/health", headers={"X-Request-ID": "trace-abc-999"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "trace-abc-999"
    assert float(response.headers["X-Process-Time-Ms"]) >= 0.0
    snap = get_metrics_snapshot()
    assert snap["total_requests"] >= 1
    assert snap["status_counts"].get("200", 0) >= 1
