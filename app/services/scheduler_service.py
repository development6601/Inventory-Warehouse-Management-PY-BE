"""Server-interval task runner. Not API/ping triggered."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.connection import SessionLocal
from app.jobs import JOB_HANDLERS
from app.jobs.low_stock_digest import emit_pending_digest_notifications
from app.models import ScheduledTask
from app.models.mixins import utc_now

logger = logging.getLogger(__name__)

_scheduler = None


def run_due_scheduled_tasks() -> int:
    """Claim and run every enabled task whose next_run_at is due.

    Uses row locks so concurrent workers cannot double-run the same task.
    Returns number of tasks executed (success or fail).
    """
    ran = 0
    db = SessionLocal()
    try:
        now = utc_now()
        due_ids = list(
            db.scalars(
                select(ScheduledTask.id).where(
                    ScheduledTask.is_enabled.is_(True),
                    ScheduledTask.next_run_at <= now,
                )
            ).all()
        )
        for task_id in due_ids:
            task = db.scalar(
                select(ScheduledTask)
                .where(ScheduledTask.id == task_id)
                .with_for_update(skip_locked=True)
            )
            if task is None:
                continue
            if not task.is_enabled or task.next_run_at > utc_now():
                db.rollback()
                continue

            handler = JOB_HANDLERS.get(task.task_key)
            task.status = "running"
            task.last_error = None
            db.add(task)
            db.commit()

            try:
                job_db = SessionLocal()
                try:
                    if handler is None:
                        raise RuntimeError(f"No handler for task_key={task.task_key}")
                    detail = handler(job_db)
                    job_db.commit()
                    if task.task_key == "low_stock_digest":
                        emit_pending_digest_notifications()
                except Exception:
                    job_db.rollback()
                    raise
                finally:
                    job_db.close()

                meta = db.get(ScheduledTask, task_id)
                assert meta is not None
                finished = utc_now()
                meta.status = "success"
                meta.last_run_at = finished
                meta.next_run_at = finished + timedelta(seconds=meta.interval_seconds)
                meta.last_error = None
                db.add(meta)
                db.commit()
                logger.info("Scheduled task %s ok: %s", task.task_key, detail)
                ran += 1
            except Exception as exc:  # noqa: BLE001 — never crash the API process
                logger.exception("Scheduled task %s failed", task.task_key)
                meta = db.get(ScheduledTask, task_id)
                if meta is not None:
                    finished = utc_now()
                    meta.status = "failed"
                    meta.last_run_at = finished
                    meta.next_run_at = finished + timedelta(
                        seconds=meta.interval_seconds
                    )
                    meta.last_error = str(exc)[:2000]
                    db.add(meta)
                    db.commit()
                ran += 1
    except Exception:
        logger.exception("run_due_scheduled_tasks crashed")
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()
    return ran


def start_scheduler() -> None:
    """Start APScheduler interval tick (every 60s). Idempotent."""
    global _scheduler
    from app.core.config import settings

    if not settings.scheduler_enabled:
        # print: uvicorn default logging hides app logger.info lines.
        print("Scheduler disabled (SCHEDULER_ENABLED=false).", flush=True)
        logger.info("Scheduler disabled (SCHEDULER_ENABLED=false).")
        return
    if _scheduler is not None:
        return

    from apscheduler.schedulers.background import BackgroundScheduler

    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(
        run_due_scheduled_tasks,
        trigger="interval",
        seconds=60,
        id="f2_due_tasks",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    sched.start()
    _scheduler = sched
    print("F2 server-interval scheduler started (tick=60s).", flush=True)
    logger.info("F2 server-interval scheduler started (tick=60s).")
    # Run once soon after boot so due work is not delayed a full minute.
    try:
        run_due_scheduled_tasks()
    except Exception:
        logger.exception("Initial scheduler sweep failed")


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("F2 scheduler stopped.")
