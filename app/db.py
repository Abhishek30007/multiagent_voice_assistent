import time
from typing import AsyncGenerator, Optional

import redis.asyncio as aioredis
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings, logger
from app.models import Base

settings = get_settings()

# Async engine (FastAPI) aur sync engine (Alembic/Celery)
async_engine = create_async_engine(settings.DATABASE_URL, echo=False, future=True, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

sync_engine = create_engine(settings.DATABASE_SYNC_URL, echo=False, pool_pre_ping=True)
SyncSessionLocal = sessionmaker(bind=sync_engine, autocommit=False, autoflush=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_sync_db() -> Session:
    return SyncSessionLocal()


async def init_db() -> None:
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


# Redis client + in-memory fallback lock (jab Redis na chal raha ho)
_redis_pool: Optional[aioredis.Redis] = None
_memory_locks: dict[str, float] = {}


async def get_redis_client() -> Optional[aioredis.Redis]:
    global _redis_pool
    if _redis_pool is None:
        try:
            _redis_pool = aioredis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=2.0)
            await _redis_pool.ping()
        except Exception as e:
            logger.warning(f"Redis unavailable, using in-memory fallback: {e}")
            _redis_pool = None
    return _redis_pool


async def close_redis_client() -> None:
    global _redis_pool
    if _redis_pool is not None:
        await _redis_pool.aclose()
        _redis_pool = None


class DistributedSyncLock:
    """Duplicate concurrent sync rokne ke liye Redis lock (with memory fallback)."""

    def __init__(self, lock_key: str, timeout_seconds: int = 600):
        self.lock_key = f"lock:{lock_key}"
        self.timeout_seconds = timeout_seconds
        self.acquired = False

    async def __aenter__(self) -> bool:
        client = await get_redis_client()
        if client is not None:
            try:
                self.acquired = bool(await client.set(self.lock_key, f"locked_{time.time()}", nx=True, ex=self.timeout_seconds))
                return self.acquired
            except Exception as e:
                logger.error(f"Redis lock error ({self.lock_key}): {e}")

        now = time.time()
        self.acquired = _memory_locks.get(self.lock_key, 0) <= now
        if self.acquired:
            _memory_locks[self.lock_key] = now + self.timeout_seconds
        return self.acquired

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if not self.acquired:
            return
        client = await get_redis_client()
        if client is not None:
            try:
                await client.delete(self.lock_key)
            except Exception as e:
                logger.error(f"Redis unlock error ({self.lock_key}): {e}")
        _memory_locks.pop(self.lock_key, None)
