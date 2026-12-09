import asyncio
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.voice.session.call_session import CallSession
from app.voice.adapters.deepgram_stt import DeepgramSTTAdapter
from app.voice.adapters.cartesia_tts import CartesiaTTSAdapter
from app.voice.adapters.twilio_adapter import TwilioVoiceAdapter
from app.agent.nodes.response_agent import _format_recent_history


class SlowTTSAdapter(CartesiaTTSAdapter):
    """Test helper TTS that simulates streaming delay so a turn can be interrupted mid-flight."""

    async def synthesize(self, text: str, voice_id=None) -> bytes:
        await asyncio.sleep(0.5)
        return await super().synthesize(text, voice_id=voice_id)


@pytest.mark.asyncio
async def test_call_session_barge_in_cancels_inflight_turn_and_preserves_history(
    db_session: AsyncSession,
    test_owner: User,
):
    session = CallSession(
        call_id="barge_001",
        caller_number="+15550001111",
        user_id=test_owner.id,
        stt_adapter=DeepgramSTTAdapter(),
        tts_adapter=SlowTTSAdapter(),
    )

    # Start turn 1 in the background (will pause in SlowTTSAdapter)
    turn1_task = asyncio.create_task(
        session.process_caller_audio(b"Hello", db_session=db_session, interrupt_active=False)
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
    turn2_res = await session.process_caller_audio(
        b"Is Abhishek free tomorrow?",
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


def test_twilio_twiml_enables_barge_in_and_media_stream():
    greeting_twiml = TwilioVoiceAdapter.generate_twiml_greeting("Hello & welcome")
    assert 'bargeIn="true"' in greeting_twiml
    assert "Hello &amp; welcome" in greeting_twiml
    assert "<Gather" in greeting_twiml and "<Say" in greeting_twiml

    stream_twiml = TwilioVoiceAdapter.generate_twiml_stream("wss://example.com/ws", "Hi")
    assert "<Connect>" in stream_twiml
    assert '<Stream url="wss://example.com/ws" />' in stream_twiml


@pytest.mark.asyncio
async def test_twilio_webhooks_keep_stateful_session_and_barge_in_endpoint(
    client: AsyncClient,
    test_owner: User,
):
    call_sid = "CA_barge_test_999"

    res1 = await client.post(
        "/api/v1/voice/twilio/incoming",
        data={"From": "+15557778888", "CallSid": call_sid},
    )
    assert res1.status_code == 200
    assert 'bargeIn="true"' in res1.text

    res2 = await client.post(
        "/api/v1/voice/twilio/process_speech",
        data={"From": "+15557778888", "CallSid": call_sid, "SpeechResult": "Hello"},
    )
    assert res2.status_code == 200
    assert 'bargeIn="true"' in res2.text

    res_barge = await client.post(
        "/api/v1/voice/barge_in",
        json={"call_id": call_sid, "spoken_text": "Hello, I'm Abhishek's"},
    )
    assert res_barge.status_code == 200
    assert res_barge.json()["data"]["interrupted"] is True
    assert res_barge.json()["data"]["interruption_count"] == 1

    res_end = await client.post(f"/api/v1/voice/end_call?call_id={call_sid}")
    assert res_end.status_code == 200


def test_websocket_voice_barge_in_flow(monkeypatch):
    import asyncio
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.v1.endpoints import voice as voice_ep
    from tests.conftest import test_engine, TestAsyncSessionLocal
    from app.models.base import Base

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
