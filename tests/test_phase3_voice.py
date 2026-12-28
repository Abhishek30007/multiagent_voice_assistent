import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models import CallLog, User
from app.voice.session import CallSession


@pytest.mark.asyncio
async def test_call_session_isolation(db_session: AsyncSession, test_owner: User):
    # Session 1
    session1 = CallSession(
        call_id="call_001",
        caller_number="+15551111111",
        user_id=test_owner.id,
    )
    # Session 2
    session2 = CallSession(
        call_id="call_002",
        caller_number="+15552222222",
        user_id=test_owner.id,
    )

    turn1 = await session1.process_turn("Audio 1", db_session=db_session)
    turn2 = await session2.process_turn("Audio 2", db_session=db_session)

    assert session1.call_id != session2.call_id
    assert session1.caller_number != session2.caller_number
    assert len(session1.chat_history) == 2  # user + assistant
    assert len(session2.chat_history) == 2

    # Verify sessions end and log into database separately
    await session1.end_call(db_session=db_session, status="completed")
    await session2.end_call(db_session=db_session, status="completed")

    res = await db_session.execute(select(CallLog).where(CallLog.user_id == test_owner.id))
    logs = res.scalars().all()
    assert len(logs) == 2


@pytest.mark.asyncio
async def test_voice_endpoints(client: AsyncClient, test_owner: User):
    # 1. Simulate voice call turn
    sim_payload = {
        "call_id": "test_sim_call_99",
        "caller_number": "+15553334444",
        "caller_text": "Is Abhishek free tomorrow?",
    }
    res_sim = await client.post("/api/v1/voice/simulate_turn", json=sim_payload)
    assert res_sim.status_code == 200
    data = res_sim.json()["data"]
    assert data["call_id"] == "test_sim_call_99"
    assert "response_text" in data

    # 2. End call
    res_end = await client.post("/api/v1/voice/end_call?call_id=test_sim_call_99")
    assert res_end.status_code == 200

    # 3. Check Call History endpoint
    res_hist = await client.get("/api/v1/calls/history")
    assert res_hist.status_code == 200
    hist_data = res_hist.json()
    assert hist_data["total"] >= 1
