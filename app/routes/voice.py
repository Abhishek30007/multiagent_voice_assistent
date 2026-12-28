import asyncio
import json
import uuid
from typing import Any, Dict, Optional

import anyio
from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.nodes import warm_up_gemini
from app.config import logger
from app.db import AsyncSessionLocal, get_db
from app.routes.core import get_or_create_owner_user
from app.schemas import APIResponse
from app.voice.adapters import CartesiaTTSAdapter, DeepgramSTTAdapter, LiveKitSIPTelephonyAdapter, TwilioVoiceAdapter
from app.voice.session import CallSession

router = APIRouter()
telephony = LiveKitSIPTelephonyAdapter()
stt_adapter = DeepgramSTTAdapter()
tts_adapter = CartesiaTTSAdapter()
_active_sessions: Dict[str, CallSession] = {}


class WebRTCTokenRequest(BaseModel):
    caller_name: Optional[str] = "Browser Tester"
    room_name: Optional[str] = None


class SimulateTurnRequest(BaseModel):
    call_id: Optional[str] = None
    caller_number: Optional[str] = "+15551234567"
    caller_text: str


class BargeInRequest(BaseModel):
    call_id: str
    spoken_text: Optional[str] = None


def _get_session(call_id: str, caller_number: str, user_id: int) -> CallSession:
    if call_id not in _active_sessions:
        _active_sessions[call_id] = CallSession(call_id, caller_number, user_id, stt_adapter, tts_adapter)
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
        "is_safe": res.get("is_safe", True),
        "interrupted": res.get("interrupted", False),
        "interruption_count": session.interruption_count,
    }


@router.post("/token")
async def generate_webrtc_token(payload: WebRTCTokenRequest):
    room = payload.room_name or f"test_room_{uuid.uuid4().hex[:8]}"
    return {"token": telephony.create_token_for_caller(room, payload.caller_name or "user"), "room_name": room, "ws_url": telephony.ws_url}


@router.post("/webhook")
async def telephony_webhook(payload: Dict[str, Any]):
    return await telephony.handle_incoming_call(payload)


@router.post("/simulate_turn", response_model=APIResponse[dict])
async def simulate_turn(payload: SimulateTurnRequest, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    call_id = payload.call_id or f"sim_{uuid.uuid4().hex[:8]}"
    session = _get_session(call_id, payload.caller_number or "+15551234567", user.id)
    res = await session.process_caller_audio(payload.caller_text.encode("utf-8"), db_session=db, interrupt_active=True)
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

    async def _run_turn(audio: bytes, seq: int) -> None:
        try:
            async with AsyncSessionLocal() as turn_db:
                res = await session.process_caller_audio(audio, db_session=turn_db, interrupt_active=False)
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
                if (active_task and not active_task.done()) or data.get("spoken_text"):
                    _cancel(active_task)
                    await websocket.send_json({"type": "interrupted", **(await session.handle_barge_in(data.get("spoken_text")))})
                turn_seq += 1
                await websocket.send_json({"type": "turn_started", "turn_seq": turn_seq})
                active_task = asyncio.create_task(_run_turn(text.encode("utf-8"), turn_seq))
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


# Twilio Webhooks
@router.post("/twilio/incoming")
async def twilio_incoming_call(request: Request, db: AsyncSession = Depends(get_db)):
    form = await request.form()
    caller = str(form.get("From", "Unknown"))
    call_sid = str(form.get("CallSid", f"tw_{uuid.uuid4().hex[:8]}"))
    user = await get_or_create_owner_user(db)
    await _get_session(call_sid, caller, user.id).get_greeting()
    twiml = TwilioVoiceAdapter.generate_twiml_greeting("Hello, I am Abhishek's AI assistant. He is currently unavailable.")
    return Response(content=twiml, media_type="application/xml")


@router.post("/twilio/process_speech")
async def twilio_process_speech(request: Request, db: AsyncSession = Depends(get_db)):
    form = await request.form()
    speech = str(form.get("SpeechResult", "")).strip()
    caller = str(form.get("From", "Unknown Caller"))
    call_sid = str(form.get("CallSid", "tw_call"))
    user = await get_or_create_owner_user(db)
    session = _get_session(call_sid, caller, user.id)

    if not speech:
        return Response(content=TwilioVoiceAdapter.generate_twiml_response("Sorry, I didn't catch that. Could you repeat?"), media_type="application/xml")
    res = await session.process_caller_audio(speech.encode("utf-8"), db_session=db, interrupt_active=True)
    return Response(content=TwilioVoiceAdapter.generate_twiml_response(res.get("response_text") or "I can take a message for Abhishek."), media_type="application/xml")


@router.post("/twilio/stream_twiml")
async def twilio_stream_twiml(request: Request):
    scheme = "wss" if request.url.scheme == "https" else "ws"
    ws_url = f"{scheme}://{request.headers.get('host', 'localhost:8000')}/api/v1/voice/twilio/media_stream"
    return Response(content=TwilioVoiceAdapter.generate_twiml_stream(ws_url, "Hello, I am Abhishek's AI assistant. How may I help you?"), media_type="application/xml")


@router.websocket("/twilio/media_stream")
async def twilio_media_stream(websocket: WebSocket):
    await websocket.accept()
    call_sid, stream_sid, session = "tw_stream", "", None
    try:
        while True:
            try:
                ev = json.loads(await websocket.receive_text())
            except json.JSONDecodeError:
                logger.warning(f"[{call_sid}] Ignoring malformed Twilio Media Stream JSON frame.")
                continue
            kind = ev.get("event")
            if kind == "start":
                meta = ev.get("start", {})
                call_sid, stream_sid = meta.get("callSid", call_sid), meta.get("streamSid", "")
                async with AsyncSessionLocal() as db:
                    session = _get_session(call_sid, "Twilio Caller", (await get_or_create_owner_user(db)).id)
            elif kind == "barge_in" and session is not None:
                await session.handle_barge_in(ev.get("spoken_text"))
                if stream_sid:
                    await websocket.send_json({"event": "clear", "streamSid": stream_sid})
            elif kind == "stop":
                await _end_and_save(call_sid)
                break
    except WebSocketDisconnect:
        if session is not None:
            with anyio.CancelScope(shield=True):
                await _end_and_save(call_sid)
        logger.info(f"[{call_sid}] Twilio Media Stream disconnected.")
