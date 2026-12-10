import json
import logging
import sys
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
hospital_id_var: ContextVar[str | None] = ContextVar("hospital_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)

_STANDARD_LOG_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)

_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "secret_key",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "api_key",
        "openai_api_key",
        "anthropic_api_key",
        "google_api_key",
        "private_key",
    }
)


def sanitize_log_data(data: Any) -> Any:
    """Recursively redact sensitive keys from structured log payloads."""
    if isinstance(data, dict):
        sanitized: dict[str, Any] = {}
        for key, value in data.items():
            key_str = str(key)
            if key_str.lower() in _SENSITIVE_KEYS:
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = sanitize_log_data(value)
        return sanitized
    if isinstance(data, list):
        return [sanitize_log_data(item) for item in data]
    if isinstance(data, tuple):
        return [sanitize_log_data(item) for item in data]
    return data


def bind_log_context(
    *,
    request_id: str | None = None,
    hospital_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Token[str | None]]:
    """Bind correlation and tenant/user identifiers into the current async context."""
    tokens: dict[str, Token[str | None]] = {}
    if request_id is not None:
        tokens["request_id"] = request_id_var.set(request_id)
    if hospital_id is not None:
        tokens["hospital_id"] = hospital_id_var.set(hospital_id)
    if user_id is not None:
        tokens["user_id"] = user_id_var.set(user_id)
    return tokens


def reset_log_context(tokens: dict[str, Token[str | None]]) -> None:
    """Restore previous contextvar values using tokens returned by bind_log_context."""
    var_map: dict[str, ContextVar[str | None]] = {
        "request_id": request_id_var,
        "hospital_id": hospital_id_var,
        "user_id": user_id_var,
    }
    for key, token in tokens.items():
        var = var_map.get(key)
        if var is not None:
            var.reset(token)


def clear_log_context() -> None:
    """Clear all correlation and tenant identifiers from the current context."""
    request_id_var.set(None)
    hospital_id_var.set(None)
    user_id_var.set(None)


def get_log_context() -> dict[str, str]:
    """Return active non-empty correlation and tenant identifiers."""
    ctx: dict[str, str] = {}
    if req_id := request_id_var.get():
        ctx["request_id"] = req_id
    if hosp_id := hospital_id_var.get():
        ctx["hospital_id"] = hosp_id
    if usr_id := user_id_var.get():
        ctx["user_id"] = usr_id
    return ctx


class JsonFormatter(logging.Formatter):
    """Structured single-line JSON log formatter with context and redaction."""

    def __init__(self, *, service: str = "medicore-backend", environment: str = "development"):
        super().__init__()
        self.service = service
        self.environment = environment

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": self.service,
            "environment": self.environment,
        }
        payload.update(get_log_context())

        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_LOG_ATTRS and not key.startswith("_")
        }
        if extras:
            payload["extra"] = sanitize_log_data(extras)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)

        return json.dumps(payload, default=str)


def configure_logging(
    *,
    level: str = "INFO",
    environment: str = "development",
    service: str = "medicore-backend",
    json_logs: bool = True,
) -> None:
    """Configure root logging with structured JSON output and clean handler setup."""
    root_logger = logging.getLogger()
    numeric_level = getattr(logging, level.strip().upper(), logging.INFO)
    root_logger.setLevel(numeric_level)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(numeric_level)
    if json_logs:
        handler.setFormatter(JsonFormatter(service=service, environment=environment))
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )

    root_logger.handlers.clear()
    root_logger.addHandler(handler)


MetricHook = Callable[[str, float, dict[str, Any]], None]
ErrorHook = Callable[[str, str, str | None, dict[str, Any]], None]


class MetricsRegistry:
    """Thread-safe in-process APM metrics collector and hook dispatcher."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._total_requests = 0
        self._error_count = 0
        self._total_latency_ms = 0.0
        self._max_latency_ms = 0.0
        self._status_counts: dict[str, int] = defaultdict(int)
        self._operation_counts: dict[str, int] = defaultdict(int)
        self._metric_hooks: list[MetricHook] = []
        self._error_hooks: list[ErrorHook] = []

    def register_metric_hook(self, hook: MetricHook) -> None:
        """Register an external APM metric callback."""
        with self._lock:
            self._metric_hooks.append(hook)

    def register_error_hook(self, hook: ErrorHook) -> None:
        """Register an external error-reporting callback."""
        with self._lock:
            self._error_hooks.append(hook)

    def record_request(
        self,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
    ) -> None:
        """Record HTTP request latency and status code metrics."""
        with self._lock:
            self._total_requests += 1
            self._total_latency_ms += duration_ms
            if duration_ms > self._max_latency_ms:
                self._max_latency_ms = duration_ms
            self._status_counts[str(status_code)] += 1
            if status_code >= 500:
                self._error_count += 1
            hooks = list(self._metric_hooks)

        tags = {"method": method, "path": path, "status_code": status_code}
        for hook in hooks:
            hook("http.request.duration_ms", duration_ms, tags)

    def record_operation(
        self,
        operation: str,
        duration_ms: float,
        tags: dict[str, Any] | None = None,
    ) -> None:
        """Record timing for a named internal operation."""
        with self._lock:
            self._operation_counts[operation] += 1
            hooks = list(self._metric_hooks)

        merged_tags = dict(tags or {})
        for hook in hooks:
            hook(f"operation.{operation}.duration_ms", duration_ms, merged_tags)

    def record_error(
        self,
        error_type: str,
        component: str,
        detail: str | None = None,
        tags: dict[str, Any] | None = None,
    ) -> None:
        """Record an application error event and notify registered error hooks."""
        with self._lock:
            self._error_count += 1
            hooks = list(self._error_hooks)

        merged_tags = dict(tags or {})
        for hook in hooks:
            hook(error_type, component, detail, merged_tags)

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of collected APM metrics."""
        with self._lock:
            avg_latency = (
                round(self._total_latency_ms / self._total_requests, 2)
                if self._total_requests > 0
                else 0.0
            )
            return {
                "total_requests": self._total_requests,
                "error_count": self._error_count,
                "avg_latency_ms": avg_latency,
                "max_latency_ms": round(self._max_latency_ms, 2),
                "status_counts": dict(self._status_counts),
                "operation_counts": dict(self._operation_counts),
                "metric_hooks": len(self._metric_hooks),
                "error_hooks": len(self._error_hooks),
            }

    def reset(self) -> None:
        """Reset all counters and registered hooks (intended for tests)."""
        with self._lock:
            self._total_requests = 0
            self._error_count = 0
            self._total_latency_ms = 0.0
            self._max_latency_ms = 0.0
            self._status_counts.clear()
            self._operation_counts.clear()
            self._metric_hooks.clear()
            self._error_hooks.clear()


_metrics_registry = MetricsRegistry()


def get_metrics_registry() -> MetricsRegistry:
    """Return the process-wide APM metrics registry."""
    return _metrics_registry


def get_metrics_snapshot() -> dict[str, Any]:
    """Return a snapshot of current application performance metrics."""
    return _metrics_registry.snapshot()


def register_metric_hook(hook: MetricHook) -> None:
    """Register a callback invoked when performance metrics are recorded."""
    _metrics_registry.register_metric_hook(hook)


def register_error_hook(hook: ErrorHook) -> None:
    """Register a callback invoked when application errors are recorded."""
    _metrics_registry.register_error_hook(hook)


@contextmanager
def measure_duration(operation: str, **tags: Any) -> Iterator[None]:
    """Measure synchronous operation duration, log it, and record APM metrics."""
    logger = logging.getLogger("medicore.perf")
    start = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        _metrics_registry.record_operation(operation, duration_ms, tags)
        logger.info(
            "Operation completed",
            extra={"operation": operation, "duration_ms": duration_ms, **tags},
        )


@asynccontextmanager
async def track_performance(operation: str, **tags: Any) -> AsyncIterator[None]:
    """Measure asynchronous operation duration, log it, and record APM metrics."""
    logger = logging.getLogger("medicore.perf")
    start = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        _metrics_registry.record_operation(operation, duration_ms, tags)
        logger.info(
            "Operation completed",
            extra={"operation": operation, "duration_ms": duration_ms, **tags},
        )


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """FastAPI/Starlette middleware for correlation IDs, JSON request logs, and APM timing."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        logger = logging.getLogger("medicore.http")
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        hospital_id = request.headers.get("X-Hospital-ID")
        tokens = bind_log_context(request_id=request_id, hospital_id=hospital_id)
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            _metrics_registry.record_request(
                request.method,
                request.url.path,
                500,
                duration_ms,
            )
            _metrics_registry.record_error(
                type(exc).__name__,
                "http",
                str(exc),
                {"method": request.method, "path": request.url.path},
            )
            logger.exception(
                "Unhandled request exception",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": 500,
                    "duration_ms": duration_ms,
                },
            )
            reset_log_context(tokens)
            raise

        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        _metrics_registry.record_request(
            request.method,
            request.url.path,
            status_code,
            duration_ms,
        )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = f"{duration_ms:.2f}"
        logger.info(
            "HTTP request completed",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": duration_ms,
            },
        )
        reset_log_context(tokens)
        return response
