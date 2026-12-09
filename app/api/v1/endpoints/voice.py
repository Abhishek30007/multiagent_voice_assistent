import asyncio
import json
import uuid
from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db, AsyncSessionLocal
from app.core.logger import logger
from app.api.v1.endpoints.auth import get_or_create_owner_user
from app.voice.adapters.sip_telephony import LiveKitSIPTelephonyAdapter
from app.voice.adapters.deepgram_stt import DeepgramSTTAdapter
from app.voice.adapters.cartesia_tts import CartesiaTTSAdapter
from app.voice.adapters.twilio_adapter import TwilioVoiceAdapter
from app.voice.session.call_session import CallSession
from app.schemas.common import APIResponse

router = APIRouter()
telephony_adapter = LiveKitSIPTelephonyAdapter()
stt_adapter = DeepgramSTTAdapter()
tts_adapter = CartesiaTTSAdapter()

# In-memory registry of active call sessions (isolated per call_id)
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


def _get_or_create_session(call_id: str, caller_number: str, user_id: int) -> CallSession:
    if call_id not in _active_sessions:
        _active_sessions[call_id] = CallSession(
            call_id=call_id,
            caller_number=caller_number,
            user_id=user_id,
            stt_adapter=stt_adapter,
            tts_adapter=tts_adapter,
        )
    return _active_sessions[call_id]


@router.post("/token", summary="Generate LiveKit WebRTC Token for Browser Testing")
async def generate_webrtc_token(payload: WebRTCTokenRequest):
    """Generates an authorized WebRTC token to connect browser audio directly to LiveKit."""
    room = payload.room_name or f"test_room_{uuid.uuid4().hex[:8]}"
    identity = payload.caller_name or "user"
    token = telephony_adapter.create_token_for_caller(room_name=room, identity=identity)
    return {
        "token": token,
        "room_name": room,
        "ws_url": telephony_adapter.ws_url,
    }


@router.post("/webhook", summary="Telephony SIP Webhook")
async def telephony_webhook(payload: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    """Receives incoming call event from SIP provider or LiveKit SIP Dispatch."""
    res = await telephony_adapter.handle_incoming_call(payload)
    return res


@router.post("/simulate_turn", response_model=APIResponse[dict], summary="Simulate Phone Call Conversation Turn")
async def simulate_turn(payload: SimulateTurnRequest, db: AsyncSession = Depends(get_db)):
    """Simulate a voice turn for browser-based testing, cancelling any in-flight turn on barge-in."""
    user = await get_or_create_owner_user(db)
    call_id = payload.call_id or f"sim_{uuid.uuid4().hex[:8]}"
    session = _get_or_create_session(call_id, payload.caller_number or "+15551234567", user.id)

    mock_audio = payload.caller_text.encode("utf-8")
    result = await session.process_caller_audio(mock_audio, db_session=db, interrupt_active=True)

    return APIResponse(
        success=True,
        message="Turn interrupted by barge-in" if result.get("interrupted") else "Turn processed",
        data={
            "call_id": call_id,
            "turn_number": session.turn_count,
            "caller_transcript": result["transcript"],
            "response_text": result["response_text"],
            "latency_ms": result["latency_ms"],
            "evidence_used": result["evidence_used"],
            "audit_trail": result.get("audit_trail", []),
            "is_safe": result.get("is_safe", True),
            "interrupted": result.get("interrupted", False),
            "interruption_count": session.interruption_count,
        },
    )


@router.post("/barge_in", response_model=APIResponse[dict], summary="Interrupt Active Voice Turn (Barge-In)")
async def trigger_barge_in(payload: BargeInRequest, db: AsyncSession = Depends(get_db)):
    """Interrupt an active AI speech/generation turn and record spoken prefix in chat_history."""
    session = _active_sessions.get(payload.call_id)
    if not session:
        user = await get_or_create_owner_user(db)
        session = _get_or_create_session(payload.call_id, "+15551234567", user.id)

    info = await session.handle_barge_in(spoken_text=payload.spoken_text)
    return APIResponse(
        success=True,
        message="Barge-in recorded and active turn cancelled",
        data=info,
    )


@router.post("/end_call", response_model=APIResponse[dict], summary="End Active Call Session")
async def end_call_session(call_id: str = Query(...), db: AsyncSession = Depends(get_db)):
    """Ends the active call session and writes audit records to database."""
    session = _active_sessions.pop(call_id, None)
    if not session:
        return APIResponse(success=True, message="Session already terminated or not found")

    await session.end_call(db_session=db, status="completed")
    return APIResponse(
        success=True,
        message=f"Call {call_id} successfully terminated and saved in history.",
    )


@router.websocket("/ws/{call_id}")
async def voice_stream_websocket(websocket: WebSocket, call_id: str):
    """Full-duplex WebSocket voice session supporting real-time barge-in cancellation."""
    await websocket.accept()
    caller_number = websocket.query_params.get("caller_number", "+15551234567")

    async with AsyncSessionLocal() as init_db:
        user = await get_or_create_owner_user(init_db)
        session = _get_or_create_session(call_id, caller_number, user.id)

    active_stream_task: Optional[asyncio.Task] = None

    async def _run_and_emit(audio_bytes: bytes, turn_seq: int) -> None:
        try:
            async with AsyncSessionLocal() as turn_db:
                result = await session.process_caller_audio(
                    audio_bytes,
                    db_session=turn_db,
                    interrupt_active=False,
                )
            if result.get("interrupted"):
                return
            await websocket.send_json({
                "type": "response",
                "call_id": call_id,
                "turn_number": session.turn_count,
                "turn_seq": turn_seq,
                "caller_transcript": result["transcript"],
                "response_text": result["response_text"],
                "latency_ms": result["latency_ms"],
                "evidence_used": result["evidence_used"],
                "audit_trail": result.get("audit_trail", []),
                "is_safe": result.get("is_safe", True),
                "interruption_count": session.interruption_count,
            })
        except asyncio.CancelledError:
            # Cancelled cleanly when caller barges in
            return
        except Exception as exc:
            logger.error(f"[{call_id}] WebSocket turn error: {exc}")
            try:
                await websocket.send_json({"type": "error", "message": str(exc)})
            except Exception:
                pass

    turn_seq = 0
    try:
        await websocket.send_json({
            "type": "ready",
            "call_id": call_id,
            "interruption_count": session.interruption_count,
        })

        while True:
            raw_msg = await websocket.receive_text()
            data = json.loads(raw_msg)
            msg_type = data.get("type")

            if msg_type == "barge_in":
                if active_stream_task and not active_stream_task.done():
                    active_stream_task.cancel()
                info = await session.handle_barge_in(spoken_text=data.get("spoken_text"))
                await websocket.send_json({"type": "interrupted", **info})

            elif msg_type == "utterance":
                text = (data.get("text") or "").strip()
                if not text:
                    continue

                # Auto-barge-in if a turn is currently running or client reports partial spoken audio
                if (active_stream_task and not active_stream_task.done()) or data.get("spoken_text"):
                    if active_stream_task and not active_stream_task.done():
                        active_stream_task.cancel()
                    info = await session.handle_barge_in(spoken_text=data.get("spoken_text"))
                    await websocket.send_json({"type": "interrupted", **info})

                turn_seq += 1
                await websocket.send_json({"type": "turn_started", "turn_seq": turn_seq})
                active_stream_task = asyncio.create_task(_run_and_emit(text.encode("utf-8"), turn_seq))

            elif msg_type == "end_call":
                if active_stream_task and not active_stream_task.done():
                    active_stream_task.cancel()
                popped = _active_sessions.pop(call_id, None)
                if popped:
                    async with AsyncSessionLocal() as end_db:
                        await popped.end_call(db_session=end_db, status="completed")
                await websocket.send_json({"type": "call_ended", "call_id": call_id})
                break

    except WebSocketDisconnect:
        if active_stream_task and not active_stream_task.done():
            active_stream_task.cancel()
        logger.info(f"[{call_id}] Voice WebSocket disconnected.")


@router.post("/twilio/incoming", summary="Twilio Incoming Telephone Call Webhook")
async def twilio_incoming_call(request: Request, db: AsyncSession = Depends(get_db)):
    """Twilio Webhook: Initial incoming phone call connection with barge-in enabled."""
    form = await request.form()
    caller = str(form.get("From", "Unknown"))
    call_sid = str(form.get("CallSid", f"tw_{uuid.uuid4().hex[:8]}"))
    logger.info(f"Incoming Twilio phone call {call_sid} from {caller}")

    user = await get_or_create_owner_user(db)
    session = _get_or_create_session(call_sid, caller, user.id)
    greeting = await session.get_greeting()

    # Keep TwiML concise (greeting already ends with "How may I help you?")
    twiml = TwilioVoiceAdapter.generate_twiml_greeting(
        "Hello, I am Abhishek's AI assistant. He is currently unavailable."
    )
    if not greeting:
        twiml = TwilioVoiceAdapter.generate_twiml_greeting("Hello.")
    return Response(content=twiml, media_type="application/xml")


@router.post("/twilio/process_speech", summary="Twilio Speech Processing Turn")
async def twilio_process_speech(request: Request, db: AsyncSession = Depends(get_db)):
    """Twilio Webhook: Stateful speech turn tied to CallSid with barge-in TwiML."""
    form = await request.form()
    speech_result = str(form.get("SpeechResult", "")).strip()
    caller = str(form.get("From", "Unknown Caller"))
    call_sid = str(form.get("CallSid", "tw_call"))

    user = await get_or_create_owner_user(db)
    session = _get_or_create_session(call_sid, caller, user.id)

    if not speech_result:
        twiml = TwilioVoiceAdapter.generate_twiml_response("Sorry, I didn't catch that. Could you repeat?")
        return Response(content=twiml, media_type="application/xml")

    result = await session.process_caller_audio(
        speech_result.encode("utf-8"),
        db_session=db,
        interrupt_active=True,
    )
    reply_text = result.get("response_text") or "I can take a message for Abhishek."

    twiml = TwilioVoiceAdapter.generate_twiml_response(reply_text)
    return Response(content=twiml, media_type="application/xml")


@router.post("/twilio/stream_twiml", summary="Twilio Media Streams TwiML Entry")
async def twilio_stream_twiml(request: Request):
    """Returns TwiML <Connect><Stream> pointing to /api/v1/voice/twilio/media_stream."""
    host = request.headers.get("host", "localhost:8000")
    scheme = "wss" if request.url.scheme == "https" else "ws"
    ws_url = f"{scheme}://{host}/api/v1/voice/twilio/media_stream"
    twiml = TwilioVoiceAdapter.generate_twiml_stream(
        stream_ws_url=ws_url,
        greeting="Hello, I am Abhishek's AI assistant. How may I help you?",
    )
    return Response(content=twiml, media_type="application/xml")


@router.websocket("/twilio/media_stream")
async def twilio_media_stream(websocket: WebSocket):
    """Twilio Media Streams WebSocket handler supporting real-time stream clear on barge-in."""
    await websocket.accept()
    call_sid = "tw_stream"
    stream_sid = ""
    session: Optional[CallSession] = None

    try:
        while True:
            raw = await websocket.receive_text()
            event = json.loads(raw)
            ev_type = event.get("event")

            if ev_type == "start":
                start_meta = event.get("start", {})
                call_sid = start_meta.get("callSid", call_sid)
                stream_sid = start_meta.get("streamSid", "")
                async with AsyncSessionLocal() as db:
                    user = await get_or_create_owner_user(db)
                    session = _get_or_create_session(call_sid, "Twilio Caller", user.id)
                logger.info(f"[{call_sid}] Twilio Media Stream started (streamSid={stream_sid})")

            elif ev_type == "barge_in" and session is not None:
                await session.handle_barge_in(spoken_text=event.get("spoken_text"))
                if stream_sid:
                    await websocket.send_json({"event": "clear", "streamSid": stream_sid})

            elif ev_type == "stop":
                if call_sid in _active_sessions:
                    popped = _active_sessions.pop(call_sid)
                    async with AsyncSessionLocal() as end_db:
                        await popped.end_call(db_session=end_db, status="completed")
                break
    except WebSocketDisconnect:
        logger.info(f"[{call_sid}] Twilio Media Stream disconnected.")
