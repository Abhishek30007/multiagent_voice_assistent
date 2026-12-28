from unittest.mock import patch
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SyncState, User
from app.services.sync import SyncManager


@pytest.mark.asyncio
async def test_get_sync_status(db_session: AsyncSession, test_owner: User):
    state1 = SyncState(
        user_id=test_owner.id,
        service_name="gmail",
        sync_status="success",
        items_synced=42,
    )
    state2 = SyncState(
        user_id=test_owner.id,
        service_name="calendar",
        sync_status="idle",
        items_synced=15,
    )
    db_session.add_all([state1, state2])
    await db_session.commit()

    status = await SyncManager.get_sync_status(db_session, test_owner.id)
    assert status["is_syncing"] is False
    assert status["services"]["gmail"]["items_synced"] == 42
    assert status["services"]["calendar"]["items_synced"] == 15


@pytest.mark.asyncio
async def test_sync_trigger_api(client: AsyncClient, test_owner: User):
    with patch("app.routes.core._run_background_sync_all") as mock_sync:
        res = await client.post("/api/v1/sync/all")
        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["data"]["status"] == "queued"


@pytest.mark.asyncio
async def test_incoming_call_queues_a_sync_in_the_worker(client: AsyncClient, test_owner: User):
    with patch("app.routes.core.task_sync_user_data.apply_async") as queue:
        queue.return_value.id = "task-1"
        res = await client.post("/api/v1/sync/incoming_call")
    assert res.status_code == 200
    assert res.json()["data"]["task_id"] == "task-1"
    assert queue.call_args.kwargs["kwargs"] == {"user_id": test_owner.id}


@pytest.mark.asyncio
async def test_incoming_call_reports_when_the_sync_cannot_start(client: AsyncClient, test_owner: User):
    with patch("app.routes.core.task_sync_user_data.apply_async", side_effect=ConnectionError("no redis")):
        res = await client.post("/api/v1/sync/incoming_call")
    assert res.status_code == 503
