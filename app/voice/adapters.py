import uuid
from typing import Any, Dict, Optional
from xml.sax.saxutils import escape

import httpx
from livekit import api

from app.config import get_settings, logger

SILENT_WAV_HEADER = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"


class DeepgramSTTAdapter:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or get_settings().DEEPGRAM_API_KEY

    async def transcribe(self, audio_data: bytes, mime_type: str = "audio/wav") -> str:
        # Simulation mode: agar plain UTF-8 text bheja gaya ho (WAV nahi)
        try:
            text = audio_data.decode("utf-8")
            if text and not text.startswith("RIFF"):
                return text
        except UnicodeDecodeError:
            pass

        if not self.api_key:
            logger.info("Deepgram API key not set. Using mock transcript.")
            return "Is Abhishek available tomorrow at 4 PM?"

        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.post(
                "https://api.deepgram.com/v1/listen?model=nova-2&smart_format=true",
                headers={"Authorization": f"Token {self.api_key}", "Content-Type": mime_type},
                content=audio_data,
            )
            res.raise_for_status()
            return res.json().get("results", {}).get("channels", [{}])[0].get("alternatives", [{}])[0].get("transcript", "")


class CartesiaTTSAdapter:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or get_settings().CARTESIA_API_KEY

    async def synthesize(self, text: str, voice_id: Optional[str] = None) -> bytes:
        if not self.api_key:
            return SILENT_WAV_HEADER + text.encode("utf-8")

        payload = {
            "model_id": "sonic-english",
            "transcript": text,
            "voice": {"mode": "id", "id": voice_id or "a0e99841-438c-4a64-b679-ae501e7d6091"},
            "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 24000},
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(
                    "https://api.cartesia.ai/tts/bytes",
                    headers={"X-API-Key": self.api_key, "Cartesia-Version": "2024-06-10", "Content-Type": "application/json"},
                    json=payload,
                )
                res.raise_for_status()
                return res.content
        except Exception as e:
            logger.warning(f"Cartesia TTS error, returning WAV stub: {e}")
            return SILENT_WAV_HEADER + text.encode("utf-8")


class LiveKitSIPTelephonyAdapter:
    def __init__(self, api_key: Optional[str] = None, api_secret: Optional[str] = None, ws_url: Optional[str] = None):
        s = get_settings()
        self.api_key = api_key or s.LIVEKIT_API_KEY or "devkey"
        self.api_secret = api_secret or s.LIVEKIT_API_SECRET or "devsecret-change-me-0123456789abcdef"
        self.ws_url = ws_url or s.LIVEKIT_URL

    def create_token_for_caller(self, room_name: str, identity: str) -> str:
        return (
            api.AccessToken(self.api_key, self.api_secret)
            .with_identity(identity)
            .with_name(f"Caller {identity}")
            .with_grants(api.VideoGrants(room_join=True, room=room_name, can_publish=True, can_subscribe=True))
            .to_jwt()
        )

    async def handle_incoming_call(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        caller = payload.get("caller_number") or payload.get("from") or "Unknown"
        ai_number = payload.get("called_number") or payload.get("to") or "+15550000000"
        call_id = payload.get("call_id") or str(uuid.uuid4())
        room = f"call_{call_id}"
        return {
            "call_id": call_id,
            "room_name": room,
            "token": self.create_token_for_caller(room, caller),
            "ws_url": self.ws_url,
            "caller_number": caller,
            "ai_number": ai_number,
            "status": "connected",
        }

    async def terminate_call(self, call_id: str) -> bool:
        logger.info(f"SIP Call Terminated: {call_id}")
        return True


class TwilioVoiceAdapter:
    @staticmethod
    def _gather_twiml(prompt: str, fallback: str) -> str:
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Gather input="speech" bargeIn="true" timeout="5" speechTimeout="auto" action="/api/v1/voice/twilio/process_speech" method="POST">
        <Say voice="Polly.Aditi">{escape(prompt)}</Say>
    </Gather>
    <Say voice="Polly.Aditi">{fallback}</Say>
</Response>"""

    @classmethod
    def generate_twiml_greeting(cls, message: str) -> str:
        return cls._gather_twiml(
            f"{message or ''} How may I help you today?",
            "I did not hear any question. Please feel free to call back. Goodbye!",
        )

    @classmethod
    def generate_twiml_response(cls, response_text: str) -> str:
        return cls._gather_twiml(
            f"{response_text or ''} Is there anything else I can help you with?",
            "Thank you for calling Abhishek's AI assistant. Goodbye!",
        )

    @staticmethod
    def generate_twiml_stream(stream_ws_url: str, greeting: str = "") -> str:
        say = f'    <Say voice="Polly.Aditi">{escape(greeting)}</Say>\n' if greeting else ""
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
{say}    <Connect>
        <Stream url="{escape(stream_ws_url or '')}" />
    </Connect>
</Response>"""
