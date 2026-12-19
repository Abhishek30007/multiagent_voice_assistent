import time
import uuid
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
_memory_locks: dict[str, tuple[str, float]] = {}  # key -> (owner_token, expiry)
_RELEASE_LOCK_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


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
        self._token = uuid.uuid4().hex

    async def __aenter__(self) -> bool:
        client = await get_redis_client()
        if client is not None:
            try:
                self.acquired = bool(await client.set(self.lock_key, self._token, nx=True, ex=self.timeout_seconds))
                return self.acquired
            except Exception as e:
                logger.error(f"Redis lock error ({self.lock_key}): {e}")

        now = time.time()
        _, expiry = _memory_locks.get(self.lock_key, ("", 0))
        self.acquired = expiry <= now
        if self.acquired:
            _memory_locks[self.lock_key] = (self._token, now + self.timeout_seconds)
        return self.acquired

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if not self.acquired:
            return
        client = await get_redis_client()
        if client is not None:
            try:
                # Sirf apna hi lock release karo (TTL expiry ke baad doosre worker ka nahi)
                await client.eval(_RELEASE_LOCK_LUA, 1, self.lock_key, self._token)
            except Exception as e:
                logger.error(f"Redis unlock error ({self.lock_key}): {e}")
        owner, _ = _memory_locks.get(self.lock_key, ("", 0))
        if owner == self._token:
            _memory_locks.pop(self.lock_key, None)
