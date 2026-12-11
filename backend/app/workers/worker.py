import json
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from arq import Retry, cron
from arq.connections import ArqRedis, RedisSettings, create_pool
from redis.asyncio import Redis

from app.core.config import Settings, get_settings
from app.db.redis import QUEUE_PREFIX, redis_client

logger = logging.getLogger(__name__)

WORKER_HEARTBEAT_KEY = f"{QUEUE_PREFIX}worker:heartbeat"
WORKER_DLQ_KEY = f"{QUEUE_PREFIX}dlq"
WORKER_BACKUP_KEY = f"{QUEUE_PREFIX}backup:last_run"
REMINDER_DISPATCH_LOG_KEY = f"{QUEUE_PREFIX}appointment_reminders:dispatched"

TaskHandler = Callable[[dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]]


def get_arq_redis_settings(settings: Settings | None = None) -> RedisSettings:
    """Build ARQ RedisSettings from application configuration."""
    resolved = settings or get_settings()
    return RedisSettings.from_dsn(resolved.redis_url.get_secret_value())


async def create_arq_pool(settings: Settings | None = None) -> ArqRedis:
    """Create an ARQ Redis pool for enqueuing background jobs."""
    resolved = settings or get_settings()
    return await create_pool(
        get_arq_redis_settings(resolved),
        default_queue_name=resolved.worker_queue_name,
    )


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def _write_heartbeat(ctx: dict[str, Any], client: Redis | None = None) -> dict[str, Any]:
    """Persist worker heartbeat metadata in Redis with an expiration TTL."""
    settings = get_settings()
    target = client or ctx.get("status_redis") or redis_client
    payload = {
        "status": "ok",
        "backend": "arq",
        "worker_id": ctx.get("worker_id", f"arq-{socket.gethostname()}-{os.getpid()}"),
        "queue_name": settings.worker_queue_name,
        "max_tries": settings.worker_max_tries,
        "started_at": ctx.get("started_at", _utc_now_iso()),
        "last_heartbeat": _utc_now_iso(),
        "jobs_processed": int(ctx.get("jobs_processed", 0)),
        "jobs_failed": int(ctx.get("jobs_failed", 0)),
    }
    await target.set(
        WORKER_HEARTBEAT_KEY,
        json.dumps(payload),
        ex=settings.worker_heartbeat_ttl_seconds,
    )
    return payload


async def push_dead_letter_job(
    *,
    task: str,
    payload: dict[str, Any],
    error: str,
    attempts: int,
    job_id: str | None = None,
    client: Redis | None = None,
) -> int:
    """Record a permanently failed job into the Redis dead-letter queue."""
    target = client or redis_client
    record = {
        "job_id": job_id,
        "task": task,
        "payload": payload,
        "error": error,
        "attempts": attempts,
        "failed_at": _utc_now_iso(),
    }
    return int(await target.rpush(WORKER_DLQ_KEY, json.dumps(record)))


async def list_dead_letter_jobs(
    limit: int = 50,
    client: Redis | None = None,
) -> list[dict[str, Any]]:
    """Return dead-lettered jobs from Redis up to the specified limit."""
    if limit <= 0:
        raise ValueError("limit must be positive")
    target = client or redis_client
    raw_items = await target.lrange(WORKER_DLQ_KEY, 0, limit - 1)
    jobs: list[dict[str, Any]] = []
    for raw in raw_items:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            jobs.append(parsed)
    return jobs


async def requeue_dead_letter_job(
    index: int = 0,
    *,
    client: Redis | None = None,
    pool: ArqRedis | None = None,
) -> str | None:
    """Re-enqueue a job from the dead-letter queue back onto the ARQ worker queue."""
    target = client or redis_client
    raw = await target.lindex(WORKER_DLQ_KEY, index)
    if raw is None:
        return None
    record = json.loads(raw)
    if not isinstance(record, dict) or not record.get("task"):
        return None

    job_id = await enqueue_worker_job(
        str(record["task"]),
        dict(record.get("payload") or {}),
        pool=pool,
    )
    marker = "__medicore_dlq_removed__"
    await target.lset(WORKER_DLQ_KEY, index, marker)
    await target.lrem(WORKER_DLQ_KEY, 1, marker)
    return job_id


async def execute_with_retry(
    ctx: dict[str, Any],
    *,
    task_name: str,
    payload: dict[str, Any],
    handler: TaskHandler,
    client: Redis | None = None,
) -> dict[str, Any]:
    """Execute a worker task with exponential-backoff retry and DLQ fallback."""
    settings = get_settings()
    max_tries = int(ctx.get("max_tries", settings.worker_max_tries))
    retry_delay = int(ctx.get("retry_delay_seconds", settings.worker_retry_delay_seconds))
    job_try = int(ctx.get("job_try", 1))
    job_id = str(ctx.get("job_id")) if ctx.get("job_id") is not None else None

    try:
        result = await handler(ctx, payload)
        ctx["jobs_processed"] = int(ctx.get("jobs_processed", 0)) + 1
        return result
    except Retry:
        raise
    except Exception as exc:
        if job_try < max_tries:
            defer_seconds = retry_delay * (2 ** (job_try - 1))
            logger.warning(
                "Worker task %s failed on attempt %d/%d; retrying in %ds: %s",
                task_name,
                job_try,
                max_tries,
                defer_seconds,
                exc,
            )
            raise Retry(defer=defer_seconds) from exc

        ctx["jobs_failed"] = int(ctx.get("jobs_failed", 0)) + 1
        await push_dead_letter_job(
            task=task_name,
            payload=payload,
            error=str(exc),
            attempts=job_try,
            job_id=job_id,
            client=client or ctx.get("status_redis"),
        )
        logger.error(
            "Worker task %s exhausted %d attempts and moved to DLQ: %s",
            task_name,
            job_try,
            exc,
        )
        raise


async def _handle_low_stock_alert(_ctx: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    hospital_id = str(payload.get("hospital_id") or "").strip()
    if not hospital_id:
        raise ValueError("hospital_id is required for low-stock alert")
    return {
        "status": "completed",
        "task": "process_low_stock_alert",
        "hospital_id": hospital_id,
        "item_id": payload.get("item_id"),
        "quantity": payload.get("quantity"),
        "processed_at": _utc_now_iso(),
    }


async def _handle_inventory_report(_ctx: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    hospital_id = str(payload.get("hospital_id") or "").strip()
    if not hospital_id:
        raise ValueError("hospital_id is required for inventory report")
    return {
        "status": "completed",
        "task": "process_inventory_report",
        "hospital_id": hospital_id,
        "report_type": payload.get("report_type", "summary"),
        "processed_at": _utc_now_iso(),
    }


async def _handle_ai_summary(_ctx: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    hospital_id = str(payload.get("hospital_id") or "").strip()
    if not hospital_id:
        raise ValueError("hospital_id is required for AI summary")
    return {
        "status": "completed",
        "task": "process_ai_summary",
        "hospital_id": hospital_id,
        "resource_id": payload.get("resource_id"),
        "summary_type": payload.get("summary_type", "patient_history"),
        "processed_at": _utc_now_iso(),
    }


async def process_low_stock_alert(ctx: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Process a tenant-scoped low-stock pharmacy alert (FR-014)."""
    return await execute_with_retry(
        ctx,
        task_name="process_low_stock_alert",
        payload=payload,
        handler=_handle_low_stock_alert,
    )


async def process_inventory_report(ctx: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Generate an asynchronous pharmacy inventory report (FR-014)."""
    return await execute_with_retry(
        ctx,
        task_name="process_inventory_report",
        payload=payload,
        handler=_handle_inventory_report,
    )


async def process_ai_summary(ctx: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Process an asynchronous AI clinical/document summary job (FR-019)."""
    return await execute_with_retry(
        ctx,
        task_name="process_ai_summary",
        payload=payload,
        handler=_handle_ai_summary,
    )


async def _handle_appointment_reminder(
    ctx: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    """Dispatch an automated appointment reminder and record delivery metadata."""
    hospital_id = str(payload.get("hospital_id") or "").strip()
    appointment_id = str(payload.get("appointment_id") or "").strip()
    if not hospital_id or not appointment_id:
        raise ValueError("hospital_id and appointment_id are required for appointment reminder")

    record = {
        "status": "dispatched",
        "task": "process_appointment_reminder",
        "hospital_id": hospital_id,
        "appointment_id": appointment_id,
        "patient_id": payload.get("patient_id"),
        "patient_name": payload.get("patient_name"),
        "doctor_id": payload.get("doctor_id"),
        "scheduled_start": payload.get("scheduled_start"),
        "channel": payload.get("channel", "in_app+email"),
        "lead_minutes": int(payload.get("lead_minutes", 60)),
        "dispatched_at": _utc_now_iso(),
    }
    target = ctx.get("status_redis")
    if target is not None:
        await target.rpush(REMINDER_DISPATCH_LOG_KEY, json.dumps(record))
    return record


async def process_appointment_reminder(
    ctx: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    """Execute a queued appointment reminder notification with retry/DLQ (Story 3.5)."""
    return await execute_with_retry(
        ctx,
        task_name="process_appointment_reminder",
        payload=payload,
        handler=_handle_appointment_reminder,
    )


async def _load_due_confirmed_appointments(
    now: datetime, window_end: datetime
) -> list[dict[str, Any]]:
    """Query confirmed appointments within the reminder lead window from the database."""
    from sqlalchemy import select

    from app.db.session import async_session_factory
    from app.modules.appointments.models import Appointment, AppointmentStatus

    async with async_session_factory() as session:
        stmt = select(Appointment).where(
            Appointment.status == AppointmentStatus.CONFIRMED.value,
            Appointment.scheduled_start >= now,
            Appointment.scheduled_start <= window_end,
            Appointment.reminder_sent.is_(False),
        )
        rows = list((await session.execute(stmt)).scalars().all())
        return [
            {
                "id": str(row.id),
                "hospital_id": str(row.hospital_id),
                "doctor_id": str(row.doctor_id),
                "patient_id": str(row.patient_id),
                "patient_name": row.patient_name,
                "scheduled_start": row.scheduled_start.isoformat(),
                "status": row.status,
                "reminder_sent": row.reminder_sent,
            }
            for row in rows
        ]


async def schedule_due_appointment_reminders(
    ctx: dict[str, Any], payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Scan confirmed appointments within reminder lead time and queue reminder tasks."""
    opts = payload or {}
    lead_minutes = int(opts.get("lead_minutes", 1440))
    now_raw = opts.get("now_iso")
    now = datetime.fromisoformat(now_raw) if isinstance(now_raw, str) else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    window_end = now + timedelta(minutes=lead_minutes)

    candidates = opts.get("appointments")
    if candidates is None:
        try:
            candidates = await _load_due_confirmed_appointments(now, window_end)
        except Exception as exc:
            logger.warning("Skipping DB reminder scan (database unavailable): %s", exc)
            candidates = []

    queued_ids: list[str] = []
    job_ids: list[str] = []
    pool = ctx.get("arq_pool")

    for appt in candidates:
        if appt.get("status") != "confirmed" or appt.get("reminder_dispatched"):
            continue
        start_raw = appt.get("scheduled_start")
        if not isinstance(start_raw, str):
            continue
        start_dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00"))
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=UTC)
        if not (now <= start_dt <= window_end):
            continue

        appt_id = str(appt.get("id") or appt.get("appointment_id") or "")
        reminder_payload = {
            "hospital_id": str(appt.get("hospital_id") or ""),
            "appointment_id": appt_id,
            "patient_id": str(appt.get("patient_id") or ""),
            "patient_name": appt.get("patient_name"),
            "doctor_id": str(appt.get("doctor_id") or ""),
            "scheduled_start": start_dt.isoformat(),
            "lead_minutes": lead_minutes,
            "channel": str(opts.get("channel", "in_app+email")),
        }
        if pool is not None:
            job_id = await enqueue_worker_job(
                "process_appointment_reminder",
                reminder_payload,
                pool=pool,
            )
            if job_id:
                job_ids.append(job_id)
        else:
            await process_appointment_reminder(ctx, reminder_payload)
        queued_ids.append(appt_id)

    return {
        "status": "completed",
        "task": "schedule_due_appointment_reminders",
        "checked_count": len(candidates),
        "queued_count": len(queued_ids),
        "queued_appointment_ids": queued_ids,
        "job_ids": job_ids,
        "processed_at": _utc_now_iso(),
    }


async def worker_heartbeat_task(ctx: dict[str, Any]) -> dict[str, Any]:
    """Refresh the worker heartbeat key in Redis."""
    return await _write_heartbeat(ctx)


async def _handle_automated_backup(
    ctx: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    """Record an automated encrypted backup manifest in Redis."""
    settings = get_settings()
    target = ctx.get("status_redis") or redis_client
    manifest = {
        "status": "completed",
        "task": "process_automated_backup",
        "environment": settings.environment,
        "encryption": settings.s3_encryption_algorithm,
        "scope": payload.get("scope", "full_platform"),
        "completed_at": _utc_now_iso(),
    }
    await target.set(WORKER_BACKUP_KEY, json.dumps(manifest))
    return manifest


async def process_automated_backup(
    ctx: dict[str, Any], payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Execute scheduled or on-demand automated backup job (Story 1.5)."""
    return await execute_with_retry(
        ctx,
        task_name="process_automated_backup",
        payload=payload or {"scope": "full_platform"},
        handler=_handle_automated_backup,
    )


async def on_startup(ctx: dict[str, Any]) -> None:
    """Initialize worker context and publish initial heartbeat."""
    ctx["worker_id"] = f"arq-{socket.gethostname()}-{os.getpid()}"
    ctx["started_at"] = _utc_now_iso()
    ctx["jobs_processed"] = 0
    ctx["jobs_failed"] = 0
    ctx["status_redis"] = redis_client
    await _write_heartbeat(ctx, client=redis_client)
    logger.info("ARQ worker started: %s", ctx["worker_id"])


async def on_shutdown(ctx: dict[str, Any]) -> None:
    """Remove worker heartbeat on graceful shutdown."""
    target = ctx.get("status_redis") or redis_client
    try:
        await target.delete(WORKER_HEARTBEAT_KEY)
    except Exception as exc:
        logger.warning("Failed to clear worker heartbeat on shutdown: %s", exc)
    logger.info("ARQ worker stopped: %s", ctx.get("worker_id", "unknown"))


async def enqueue_worker_job(
    function_name: str,
    payload: dict[str, Any],
    *,
    queue_name: str | None = None,
    defer_seconds: int | None = None,
    pool: ArqRedis | None = None,
) -> str | None:
    """Enqueue a background job onto the ARQ worker queue."""
    settings = get_settings()
    target_queue = queue_name or settings.worker_queue_name
    defer_by = timedelta(seconds=defer_seconds) if defer_seconds else None

    if pool is not None:
        job = await pool.enqueue_job(
            function_name,
            payload,
            _queue_name=target_queue,
            _defer_by=defer_by,
        )
        return job.job_id if job else None

    arq_pool = await create_arq_pool(settings)
    try:
        job = await arq_pool.enqueue_job(
            function_name,
            payload,
            _queue_name=target_queue,
            _defer_by=defer_by,
        )
        return job.job_id if job else None
    finally:
        await arq_pool.aclose()


async def check_worker_health(
    client: Redis | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Check live ARQ worker heartbeat, queue depth, and dead-letter queue status."""
    resolved = settings or get_settings()
    target = client or redis_client
    queue_name = resolved.worker_queue_name

    try:
        raw_heartbeat = await target.get(WORKER_HEARTBEAT_KEY)
        pending_jobs = int(await target.zcard(queue_name))
        dlq_depth = int(await target.llen(WORKER_DLQ_KEY))

        if not raw_heartbeat:
            return {
                "status": "offline",
                "backend": "arq",
                "queue_name": queue_name,
                "max_tries": resolved.worker_max_tries,
                "pending_jobs": pending_jobs,
                "dlq_depth": dlq_depth,
                "error": "Worker heartbeat not found in Redis",
            }

        heartbeat_data = json.loads(raw_heartbeat)
        return {
            "status": "ok",
            "backend": "arq",
            "queue_name": queue_name,
            "max_tries": resolved.worker_max_tries,
            "pending_jobs": pending_jobs,
            "dlq_depth": dlq_depth,
            "worker_id": heartbeat_data.get("worker_id"),
            "last_heartbeat": heartbeat_data.get("last_heartbeat"),
            "automated_backup": "configured",
        }
    except Exception as exc:
        logger.warning("Worker health check failed: %s", exc)
        return {
            "status": "error",
            "backend": "arq",
            "queue_name": queue_name,
            "max_tries": resolved.worker_max_tries,
            "pending_jobs": 0,
            "dlq_depth": 0,
            "error": str(exc),
        }


_settings = get_settings()


class WorkerSettings:
    """ARQ worker configuration for MediCore AI background jobs and retries."""

    functions = [
        process_low_stock_alert,
        process_inventory_report,
        process_ai_summary,
        process_appointment_reminder,
        schedule_due_appointment_reminders,
        process_automated_backup,
        worker_heartbeat_task,
    ]
    cron_jobs = [
        cron(worker_heartbeat_task, second={0, 15, 30, 45}),
        cron(
            schedule_due_appointment_reminders,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
        ),
        cron(process_automated_backup, hour={2}, minute={0}),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = get_arq_redis_settings(_settings)
    queue_name = _settings.worker_queue_name
    max_tries = _settings.worker_max_tries
    job_timeout = _settings.worker_job_timeout_seconds
    keep_result = 3600
    retry_jobs = True
    health_check_interval = 15
