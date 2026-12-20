"""Periodic synchronisation using APScheduler (in-process, single instance)."""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from sqlalchemy import select

from app.db.session import SessionLocal
from app.services import sync
from app.models.sites import ManagedSite
from app.services.settings_store import SYNC_INTERVALS

log = logging.getLogger(__name__)

JOB_ID = "omada-sync"
_scheduler: AsyncIOScheduler | None = None


async def _job() -> None:
    if sync.is_running():
        log.info("Skipping scheduled synchronisation – another one is running")
        return
    try:
        with SessionLocal() as db:
            site_ids = [s.id for s in db.scalars(select(ManagedSite).where(
                ManagedSite.status == "live", ManagedSite.sync_interval != "manual")).all()]
        if not site_ids:
            await sync.run_sync("scheduled")
            return
        for site_id in site_ids:
            if sync.is_running():
                break
            await sync.run_sync("scheduled", site_id)
    except sync.SyncError as exc:
        log.info("Scheduled synchronisation skipped: %s", exc)
    except Exception:  # noqa: BLE001
        log.exception("Scheduled synchronisation crashed")


def start() -> None:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone="UTC")
        _scheduler.start()
    reschedule()


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def reschedule() -> None:
    if _scheduler is None:
        return
    with SessionLocal() as db:
        intervals = [s.sync_interval for s in db.scalars(select(ManagedSite)).all()
                     if s.sync_interval and s.sync_interval != "manual"]
        seconds_list = [SYNC_INTERVALS[i] for i in intervals if SYNC_INTERVALS.get(i)]
        interval = min(intervals, key=lambda i: SYNC_INTERVALS.get(i) or 10**9) if intervals else "manual"
    seconds = min(seconds_list) if seconds_list else None
    if _scheduler.get_job(JOB_ID):
        _scheduler.remove_job(JOB_ID)
    if seconds:
        _scheduler.add_job(_job, IntervalTrigger(seconds=seconds), id=JOB_ID, max_instances=1, coalesce=True,
                           misfire_grace_time=60)
        log.info("Automatic synchronisation scheduled every %s", interval)
    else:
        log.info("Automatic synchronisation disabled (manual mode)")


def next_run() -> str | None:
    if _scheduler is None:
        return None
    job = _scheduler.get_job(JOB_ID)
    return job.next_run_time.isoformat() if job and job.next_run_time else None
