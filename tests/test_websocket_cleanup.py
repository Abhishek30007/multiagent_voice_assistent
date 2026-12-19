import asyncio
import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.main import app
from app.models import Base
from app.routes import voice as voice_ep


def test_websocket_invalid_json_and_disconnect_cleanup(monkeypatch, tmp_path):
    db_file = tmp_path / "ws_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    session_local = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(_setup())
    monkeypatch.setattr(voice_ep, "AsyncSessionLocal", session_local)

    call_id = "ws_disconnect_cleanup_01"
    try:
        client = TestClient(app)
        with client.websocket_connect(f"/api/v1/voice/ws/{call_id}") as ws:
            assert ws.receive_json()["type"] == "ready"
            assert call_id in voice_ep._active_sessions

            # Malformed JSON should return an error frame instead of crashing the socket
            ws.send_text("{not valid json")
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "Invalid JSON" in err["message"]

            # Socket must remain usable after malformed frame
            ws.send_json({"type": "barge_in"})
            assert ws.receive_json()["type"] == "interrupted"

        # Disconnecting without end_call must still evict the session and save CallLog
        assert call_id not in voice_ep._active_sessions
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute("SELECT call_status FROM call_logs WHERE call_id = ?", (call_id,)).fetchall()
        assert rows == [("completed",)]
    finally:
        voice_ep._active_sessions.pop(call_id, None)
