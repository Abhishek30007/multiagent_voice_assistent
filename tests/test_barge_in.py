import asyncio
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.voice import session as session_module
from app.voice.session import CallSession
from app.agent.nodes import _format_recent_history


@pytest.mark.asyncio
async def test_call_session_barge_in_cancels_inflight_turn_and_preserves_history(
    db_session: AsyncSession,
    test_owner: User,
    monkeypatch,
):
    real_graph = session_module.personal_ai_graph

    class SlowGraph:
        """Answers after half a second, so a turn can be interrupted on the way."""

        async def ainvoke(self, *args, **kwargs):
            result = await real_graph.ainvoke(*args, **kwargs)
            await asyncio.sleep(0.5)
            return result

    monkeypatch.setattr(session_module, "personal_ai_graph", SlowGraph())
    session = CallSession(
        call_id="barge_001",
        caller_number="+15550001111",
        user_id=test_owner.id,
    )

    # Start turn 1 in the background (it pauses in SlowGraph)
    turn1_task = asyncio.create_task(
        session.process_turn("Hello", db_session=db_session, interrupt_active=False)
    )
    await asyncio.sleep(0.1)

    # Caller interrupts mid-response with spoken prefix
    info = await session.handle_barge_in(spoken_text="Hello, I'm Abhishek's")
    turn1_res = await turn1_task

    assert info["interrupted"] is True
    assert info["cancelled_in_flight"] is True
    assert info["interruption_count"] == 1
    assert turn1_res["interrupted"] is True
    assert session.chat_history[-1]["role"] == "assistant"
    assert session.chat_history[-1]["content"] == "Hello, I'm Abhishek's [interrupted]"

    # Follow-up turn keeps the interrupted history instead of erasing it
    turn2_res = await session.process_turn(
        "Is Abhishek free tomorrow?",
        db_session=db_session,
        interrupt_active=True,
    )
    assert turn2_res["interrupted"] is False
    assert len(session.chat_history) == 4  # user1, assistant1[interrupted], user2, assistant2
    assert "[interrupted]" in session.chat_history[1]["content"]


def test_format_recent_history_preserves_interrupted_cues_and_dedupes_current_query():
    history = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hello, I'm Abhishek's [interrupted]"},
        {"role": "user", "content": "When is his next meeting?"},
    ]
    formatted = _format_recent_history(history, "When is his next meeting?")
    assert "Caller: Hello" in formatted
    assert "Assistant: Hello, I'm Abhishek's [interrupted]" in formatted
    assert "When is his next meeting?" not in formatted


@pytest.mark.asyncio
async def test_barge_in_endpoint_keeps_the_session(client: AsyncClient, test_owner: User):
    call_id = "barge_test_999"
    turn = await client.post("/api/v1/voice/simulate_turn", json={"call_id": call_id, "caller_text": "Hello"})
    assert turn.status_code == 200

    barge = await client.post("/api/v1/voice/barge_in", json={"call_id": call_id, "spoken_text": "Hello, I'm Abhishek's"})
    assert barge.status_code == 200
    assert barge.json()["data"]["interrupted"] is True
    assert barge.json()["data"]["interruption_count"] == 1

    ended = await client.post(f"/api/v1/voice/end_call?call_id={call_id}")
    assert ended.status_code == 200


def test_websocket_voice_barge_in_flow(monkeypatch):
    import asyncio
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routes import voice as voice_ep
    from tests.conftest import test_engine, TestAsyncSessionLocal
    from app.models import Base

    async def _setup():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def _teardown():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

    asyncio.run(_setup())
    monkeypatch.setattr(voice_ep, "AsyncSessionLocal", TestAsyncSessionLocal)

    try:
        client = TestClient(app)
        with client.websocket_connect("/api/v1/voice/ws/ws_barge_01") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            assert ready["call_id"] == "ws_barge_01"

            ws.send_json({"type": "utterance", "text": "Hello"})
            started = ws.receive_json()
            assert started["type"] == "turn_started"
            resp = ws.receive_json()
            assert resp["type"] == "response"
            assert "Abhishek's AI assistant" in resp["response_text"]

            # Simulate caller barging in mid-playback
            ws.send_json({"type": "barge_in", "spoken_text": "Hello, I'm Abhishek's"})
            interrupted = ws.receive_json()
            assert interrupted["type"] == "interrupted"
            assert interrupted["interruption_count"] == 1

            ws.send_json({"type": "end_call"})
            ended = ws.receive_json()
            assert ended["type"] == "call_ended"
    finally:
        asyncio.run(_teardown())
