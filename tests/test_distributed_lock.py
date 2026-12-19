import time
from unittest.mock import AsyncMock, patch

import pytest

from app import db


@pytest.mark.asyncio
async def test_memory_lock_does_not_release_another_workers_lock():
    key = "test_owner_race"
    lock_a = db.DistributedSyncLock(key, timeout_seconds=1)
    lock_b = db.DistributedSyncLock(key, timeout_seconds=60)
    lock_c = db.DistributedSyncLock(key, timeout_seconds=60)

    with patch.object(db, "get_redis_client", AsyncMock(return_value=None)):
        assert await lock_a.__aenter__() is True
        # Simulate TTL expiry of lock_a so lock_b legitimately acquires the key
        owner_a, _ = db._memory_locks[lock_a.lock_key]
        db._memory_locks[lock_a.lock_key] = (owner_a, time.time() - 1)

        assert await lock_b.__aenter__() is True

        # lock_a exiting must NOT delete lock_b's active lock
        await lock_a.__aexit__(None, None, None)
        assert await lock_c.__aenter__() is False

        # lock_b exiting releases its own lock cleanly
        await lock_b.__aexit__(None, None, None)
        assert lock_b.lock_key not in db._memory_locks


@pytest.mark.asyncio
async def test_redis_lock_uses_owner_token_and_atomic_lua_release():
    fake_redis = AsyncMock()
    fake_redis.set.return_value = True
    fake_redis.eval.return_value = 1
    lock = db.DistributedSyncLock("redis_owner_test", timeout_seconds=30)

    with patch.object(db, "get_redis_client", AsyncMock(return_value=fake_redis)):
        assert await lock.__aenter__() is True
        set_args = fake_redis.set.call_args
        assert set_args.args == (lock.lock_key, lock._token)
        assert set_args.kwargs == {"nx": True, "ex": 30}

        await lock.__aexit__(None, None, None)
        fake_redis.delete.assert_not_called()
        fake_redis.eval.assert_called_once_with(db._RELEASE_LOCK_LUA, 1, lock.lock_key, lock._token)
