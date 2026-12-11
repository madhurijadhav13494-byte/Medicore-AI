import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from arq import Retry
from fastapi.testclient import TestClient

from app.main import app
from app.workers import worker as worker_mod


def test_worker_settings_configuration() -> None:
    ws = worker_mod.WorkerSettings
    fn_names = {fn.__name__ for fn in ws.functions}
    assert {
        "process_low_stock_alert",
        "process_inventory_report",
        "process_ai_summary",
        "worker_heartbeat_task",
    }.issubset(fn_names)
    assert len(ws.cron_jobs) >= 1
    assert ws.retry_jobs is True
    assert ws.max_tries >= 1
    assert ws.queue_name == "medicore:queue:arq"
    assert ws.redis_settings.host is not None


async def test_registered_worker_tasks_succeed() -> None:
    ctx: dict[str, object] = {"job_try": 1, "max_tries": 3, "jobs_processed": 0}

    alert_res = await worker_mod.process_low_stock_alert(
        ctx,
        {"hospital_id": "hosp-1", "item_id": "med-42", "quantity": 4},
    )
    assert alert_res["status"] == "completed"
    assert alert_res["hospital_id"] == "hosp-1"

    report_res = await worker_mod.process_inventory_report(
        ctx,
        {"hospital_id": "hosp-1", "report_type": "monthly"},
    )
    assert report_res["status"] == "completed"
    assert report_res["report_type"] == "monthly"

    ai_res = await worker_mod.process_ai_summary(
        ctx,
        {"hospital_id": "hosp-1", "resource_id": "pat-9", "summary_type": "lab_report"},
    )
    assert ai_res["status"] == "completed"
    assert ai_res["summary_type"] == "lab_report"
    assert ctx["jobs_processed"] == 3


async def test_execute_with_retry_defers_and_moves_to_dlq() -> None:
    mock_redis = AsyncMock()

    async def failing_handler(
        _ctx: dict[str, object], _payload: dict[str, object]
    ) -> dict[str, object]:
        raise RuntimeError("transient upstream timeout")

    retry_ctx: dict[str, object] = {
        "job_id": "job-101",
        "job_try": 1,
        "max_tries": 3,
        "retry_delay_seconds": 5,
    }
    with pytest.raises(Retry) as retry_exc:
        await worker_mod.execute_with_retry(
            retry_ctx,
            task_name="process_ai_summary",
            payload={"hospital_id": "hosp-1"},
            handler=failing_handler,
            client=mock_redis,
        )
    assert retry_exc.value.defer_score == 5000
    mock_redis.rpush.assert_not_awaited()

    final_ctx: dict[str, object] = {
        "job_id": "job-101",
        "job_try": 3,
        "max_tries": 3,
        "retry_delay_seconds": 5,
        "jobs_failed": 0,
    }
    with pytest.raises(RuntimeError, match="transient upstream timeout"):
        await worker_mod.execute_with_retry(
            final_ctx,
            task_name="process_ai_summary",
            payload={"hospital_id": "hosp-1"},
            handler=failing_handler,
            client=mock_redis,
        )
    assert final_ctx["jobs_failed"] == 1
    mock_redis.rpush.assert_awaited_once()
    dlq_key, dlq_raw = mock_redis.rpush.call_args.args
    assert dlq_key == worker_mod.WORKER_DLQ_KEY
    dlq_record = json.loads(dlq_raw)
    assert dlq_record["job_id"] == "job-101"
    assert dlq_record["task"] == "process_ai_summary"
    assert dlq_record["attempts"] == 3


async def test_enqueue_and_dlq_helpers() -> None:
    mock_pool = AsyncMock()
    mock_job = MagicMock()
    mock_job.job_id = "arq-job-77"
    mock_pool.enqueue_job.return_value = mock_job

    job_id = await worker_mod.enqueue_worker_job(
        "process_low_stock_alert",
        {"hospital_id": "hosp-2", "item_id": "sku-9"},
        defer_seconds=10,
        pool=mock_pool,
    )
    assert job_id == "arq-job-77"
    mock_pool.enqueue_job.assert_awaited_once()

    mock_redis = AsyncMock()
    dlq_entry = json.dumps(
        {
            "job_id": "arq-job-77",
            "task": "process_low_stock_alert",
            "payload": {"hospital_id": "hosp-2"},
            "error": "boom",
            "attempts": 3,
        }
    )
    mock_redis.lrange.return_value = [dlq_entry]
    mock_redis.lindex.return_value = dlq_entry

    listed = await worker_mod.list_dead_letter_jobs(limit=10, client=mock_redis)
    assert len(listed) == 1
    assert listed[0]["job_id"] == "arq-job-77"

    requeued_id = await worker_mod.requeue_dead_letter_job(0, client=mock_redis, pool=mock_pool)
    assert requeued_id == "arq-job-77"
    mock_redis.lset.assert_awaited_once()
    mock_redis.lrem.assert_awaited_once()


async def test_worker_lifecycle_and_health_check(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_redis = AsyncMock()
    monkeypatch.setattr(worker_mod, "redis_client", mock_redis)

    ctx: dict[str, object] = {}
    await worker_mod.on_startup(ctx)
    mock_redis.set.assert_awaited_once()
    key, raw = mock_redis.set.call_args.args
    assert key == worker_mod.WORKER_HEARTBEAT_KEY
    heartbeat_payload = json.loads(raw)
    assert heartbeat_payload["status"] == "ok"
    assert heartbeat_payload["backend"] == "arq"

    mock_redis.get.return_value = raw
    mock_redis.zcard.return_value = 2
    mock_redis.llen.return_value = 0

    healthy = await worker_mod.check_worker_health(client=mock_redis)
    assert healthy["status"] == "ok"
    assert healthy["backend"] == "arq"
    assert healthy["pending_jobs"] == 2
    assert healthy["dlq_depth"] == 0

    await worker_mod.on_shutdown(ctx)
    mock_redis.delete.assert_awaited_once_with(worker_mod.WORKER_HEARTBEAT_KEY)

    mock_redis.get.return_value = None
    offline = await worker_mod.check_worker_health(client=mock_redis)
    assert offline["status"] == "offline"

    mock_redis.get.side_effect = ConnectionRefusedError("redis down")
    errored = await worker_mod.check_worker_health(client=mock_redis)
    assert errored["status"] == "error"
    assert "redis down" in errored["error"]


def test_system_status_reports_worker_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.main.check_database_health",
        AsyncMock(
            return_value={
                "status": "ok",
                "dialect": "postgresql+asyncpg",
                "pgvector_enabled": True,
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_migration_status",
        AsyncMock(return_value={"status": "ok", "current_revision": "0001_initial_foundation"}),
    )
    monkeypatch.setattr(
        "app.main.check_redis_health",
        AsyncMock(return_value={"status": "ok", "namespaces": ["session", "cache", "queue"]}),
    )
    monkeypatch.setattr(
        "app.main.check_storage_health",
        AsyncMock(
            return_value={
                "status": "ok",
                "bucket": "medicore-documents",
                "encryption": "AES256",
            }
        ),
    )
    monkeypatch.setattr(
        "app.main.check_worker_health",
        AsyncMock(
            return_value={
                "status": "ok",
                "backend": "arq",
                "queue_name": "medicore:queue:arq",
                "max_tries": 3,
                "pending_jobs": 0,
                "dlq_depth": 0,
            }
        ),
    )

    client = TestClient(app)
    ok_resp = client.get("/api/v1/status")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["worker"]["status"] == "ok"
    assert ok_resp.json()["worker"]["backend"] == "arq"

    monkeypatch.setattr(
        "app.main.check_worker_health",
        AsyncMock(
            return_value={
                "status": "offline",
                "backend": "arq",
                "queue_name": "medicore:queue:arq",
                "error": "Worker heartbeat not found in Redis",
            }
        ),
    )
    degraded_resp = client.get("/api/v1/status")
    assert degraded_resp.status_code == 503
    assert degraded_resp.json()["status"] == "degraded"
    assert degraded_resp.json()["worker"]["status"] == "offline"


@pytest.mark.asyncio
async def test_automated_backup_job_records_manifest_and_cron_is_configured() -> None:
    from app.workers.worker import WORKER_BACKUP_KEY, WorkerSettings, process_automated_backup

    fake_redis = AsyncMock()
    ctx = {"status_redis": fake_redis, "job_try": 1, "max_tries": 3}
    result = await process_automated_backup(ctx, {"scope": "nightly_test"})

    assert result["status"] == "completed"
    assert result["task"] == "process_automated_backup"
    assert result["scope"] == "nightly_test"
    fake_redis.set.assert_awaited_once()
    assert fake_redis.set.call_args.args[0] == WORKER_BACKUP_KEY
    assert process_automated_backup in WorkerSettings.functions
    assert len(WorkerSettings.cron_jobs) >= 2


@pytest.mark.asyncio
async def test_appointment_reminder_task_and_scheduler() -> None:
    from app.workers.worker import (
        REMINDER_DISPATCH_LOG_KEY,
        WorkerSettings,
        process_appointment_reminder,
        schedule_due_appointment_reminders,
    )

    assert process_appointment_reminder in WorkerSettings.functions
    assert schedule_due_appointment_reminders in WorkerSettings.functions

    fake_redis = AsyncMock()
    ctx = {"status_redis": fake_redis, "job_try": 1, "max_tries": 3}

    dispatched = await process_appointment_reminder(
        ctx,
        {
            "hospital_id": "hosp-1",
            "appointment_id": "appt-1",
            "patient_id": "pat-1",
            "patient_name": "Jane Doe",
            "scheduled_start": "2026-12-14T10:00:00+00:00",
            "lead_minutes": 120,
        },
    )
    assert dispatched["status"] == "dispatched"
    assert dispatched["appointment_id"] == "appt-1"
    fake_redis.rpush.assert_awaited_once()
    assert fake_redis.rpush.call_args.args[0] == REMINDER_DISPATCH_LOG_KEY

    sched_res = await schedule_due_appointment_reminders(
        ctx,
        {
            "now_iso": "2026-12-14T08:00:00+00:00",
            "lead_minutes": 180,
            "appointments": [
                {
                    "id": "appt-due",
                    "hospital_id": "hosp-1",
                    "doctor_id": "doc-1",
                    "patient_id": "pat-1",
                    "scheduled_start": "2026-12-14T09:30:00+00:00",
                    "status": "confirmed",
                },
                {
                    "id": "appt-not-confirmed",
                    "hospital_id": "hosp-1",
                    "doctor_id": "doc-1",
                    "patient_id": "pat-2",
                    "scheduled_start": "2026-12-14T09:30:00+00:00",
                    "status": "scheduled",
                },
                {
                    "id": "appt-too-far",
                    "hospital_id": "hosp-1",
                    "doctor_id": "doc-1",
                    "patient_id": "pat-3",
                    "scheduled_start": "2026-12-15T09:30:00+00:00",
                    "status": "confirmed",
                },
            ],
        },
    )
    assert sched_res["checked_count"] == 3
    assert sched_res["queued_count"] == 1
    assert sched_res["queued_appointment_ids"] == ["appt-due"]
