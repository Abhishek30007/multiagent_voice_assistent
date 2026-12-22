import asyncio

from celery import Celery
from celery.schedules import crontab
from sqlalchemy import select

from app.config import get_settings, logger
from app.db import AsyncSessionLocal, async_engine, close_redis_client
from app.models import User
from app.services.sync import SyncManager

settings = get_settings()

celery_app = Celery(
    "personal_ai_twin_workers",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.workers"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=1800,
    beat_schedule={
        "periodic-incremental-sync": {
            "task": "app.workers.task_scheduled_sync_all",
            "schedule": crontab(minute=f"*/{settings.AUTO_SYNC_INTERVAL_MINUTES}"),
        },
    },
)


def _run_task(coro):
    """Each asyncio.run() makes a new event loop, so pooled connections must not outlive it."""

    async def _with_cleanup():
        try:
            return await coro
        finally:
            await close_redis_client()
            await async_engine.dispose()

    return asyncio.run(_with_cleanup())


@celery_app.task(name="app.workers.task_sync_user_data", bind=True, max_retries=3)
def task_sync_user_data(self, user_id: int, force_full: bool = False):
    async def _run():
        async with AsyncSessionLocal() as session:
            user = (await session.execute(select(User).where(User.id == user_id))).scalars().first()
            if not user:
                return {"success": False, "error": "User not found"}
            return await SyncManager.sync_all_for_user(session, user, force_full=force_full)

    try:
        return _run_task(_run())
    except Exception as exc:
        logger.error(f"Sync task failed for user_id={user_id}: {exc}")
        raise self.retry(exc=exc, countdown=60)


@celery_app.task(name="app.workers.task_scheduled_sync_all")
def task_scheduled_sync_all():
    async def _dispatch():
        async with AsyncSessionLocal() as session:
            users = (await session.execute(select(User).where(User.is_active == True))).scalars().all()
            for u in users:
                task_sync_user_data.delay(user_id=u.id, force_full=False)

    _run_task(_dispatch())
