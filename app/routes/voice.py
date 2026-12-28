import asyncio
import json
import uuid
from typing import Any, Dict, Optional

import anyio
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.nodes import warm_up_gemini
from app.config import logger
from app.db import AsyncSessionLocal, get_db
from app.routes.core import get_or_create_owner_user
from app.schemas import APIResponse
from app.telemetry import metrics_collector
from app.voice.session import CallSession

router = APIRouter()
_active_sessions: Dict[str, CallSession] = {}


class SimulateTurnRequest(BaseModel):
    call_id: Optional[str] = None
    caller_number: Optional[str] = "+15551234567"
    caller_text: str


class BargeInRequest(BaseModel):
    call_id: str
    spoken_text: Optional[str] = None


def _get_session(call_id: str, caller_number: str, user_id: int) -> CallSession:
    if call_id not in _active_sessions:
        _active_sessions[call_id] = CallSession(call_id, caller_number, user_id)
    return _active_sessions[call_id]


def _cancel(task: Optional[asyncio.Task]) -> None:
    if task and not task.done():
        task.cancel()


async def _end_and_save(call_id: str) -> None:
    session = _active_sessions.pop(call_id, None)
    if session:
        async with AsyncSessionLocal() as db:
            await session.end_call(db_session=db, status="completed")


def _turn_payload(call_id: str, session: CallSession, res: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "call_id": call_id,
        "turn_number": session.turn_count,
        "caller_transcript": res["transcript"],
        "response_text": res["response_text"],
        "latency_ms": res["latency_ms"],
        "evidence_used": res["evidence_used"],
        "caller_message": res.get("caller_message"),
        "audit_trail": res.get("audit_trail", []),
        "route": res.get("route"),
        "gemini": res.get("gemini", False),
        "is_safe": res.get("is_safe", True),
        "interrupted": res.get("interrupted", False),
        "interruption_count": session.interruption_count,
    }


@router.post("/simulate_turn", response_model=APIResponse[dict])
async def simulate_turn(payload: SimulateTurnRequest, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    call_id = payload.call_id or f"sim_{uuid.uuid4().hex[:8]}"
    session = _get_session(call_id, payload.caller_number or "+15551234567", user.id)
    res = await session.process_turn(payload.caller_text, db_session=db, interrupt_active=True)
    return APIResponse(
        success=True,
        message="Turn interrupted by barge-in" if res.get("interrupted") else "Turn processed",
        data=_turn_payload(call_id, session, res),
    )


@router.post("/barge_in", response_model=APIResponse[dict])
async def trigger_barge_in(payload: BargeInRequest, db: AsyncSession = Depends(get_db)):
    session = _active_sessions.get(payload.call_id)
    if not session:
        user = await get_or_create_owner_user(db)
        session = _get_session(payload.call_id, "+15551234567", user.id)
    return APIResponse(success=True, message="Barge-in recorded and active turn cancelled", data=await session.handle_barge_in(payload.spoken_text))


@router.post("/end_call", response_model=APIResponse[dict])
async def end_call_session(call_id: str = Query(...), db: AsyncSession = Depends(get_db)):
    session = _active_sessions.pop(call_id, None)
    if not session:
        return APIResponse(success=True, message="Session already terminated or not found")
    await session.end_call(db_session=db, status="completed")
    return APIResponse(success=True, message=f"Call {call_id} successfully terminated and saved in history.")


@router.websocket("/ws/{call_id}")
async def voice_stream_websocket(websocket: WebSocket, call_id: str):
    await websocket.accept()
    caller = websocket.query_params.get("caller_number", "+15551234567")
    async with AsyncSessionLocal() as db:
        user = await get_or_create_owner_user(db)
        session = _get_session(call_id, caller, user.id)

    active_task: Optional[asyncio.Task] = None
    turn_seq = 0
    warm_up = asyncio.create_task(asyncio.to_thread(warm_up_gemini))  # during the greeting, so the first answer is quick

    async def _run_turn(text: str, seq: int) -> None:
        try:
            async with AsyncSessionLocal() as turn_db:
                res = await session.process_turn(text, db_session=turn_db, interrupt_active=False)
            if not res.get("interrupted"):
                await websocket.send_json({"type": "response", "turn_seq": seq, **_turn_payload(call_id, session, res)})
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.error(f"[{call_id}] WS turn error: {exc}")
            try:
                await websocket.send_json({"type": "error", "message": str(exc)})
            except Exception:
                pass

    try:
        await websocket.send_json({"type": "ready", "call_id": call_id, "interruption_count": session.interruption_count})
        while True:
            try:
                data = json.loads(await websocket.receive_text())
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid JSON message."})
                continue
            kind = data.get("type")

            if kind == "barge_in":
                _cancel(active_task)
                await websocket.send_json({"type": "interrupted", **(await session.handle_barge_in(data.get("spoken_text")))})
            elif kind == "utterance":
                text = (data.get("text") or "").strip()
                if not text:
                    continue
                if data.get("replaces"):
                    _cancel(active_task)
                    await session.forget_last_turn()
                elif (active_task and not active_task.done()) or data.get("spoken_text"):
                    _cancel(active_task)
                    await websocket.send_json({"type": "interrupted", **(await session.handle_barge_in(data.get("spoken_text")))})
                session.remember_before_turn()
                turn_seq += 1
                await websocket.send_json({"type": "turn_started", "turn_seq": turn_seq})
                active_task = asyncio.create_task(_run_turn(text, turn_seq))
            elif kind == "timing":
                if isinstance(data.get("answer_ms"), (int, float)):
                    metrics_collector.record_latency("last_word_to_answer", float(data["answer_ms"]))
            elif kind == "end_call":
                _cancel(active_task)
                await _end_and_save(call_id)
                await websocket.send_json({"type": "call_ended", "call_id": call_id})
                break
    except WebSocketDisconnect:
        _cancel(active_task)
        _cancel(warm_up)
        # Disconnect hone par session leak na ho aur CallLog DB mein save ho
        with anyio.CancelScope(shield=True):
            await _end_and_save(call_id)
        logger.info(f"[{call_id}] Voice WebSocket disconnected.")
