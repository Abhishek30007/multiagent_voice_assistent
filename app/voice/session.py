import asyncio
import datetime
import json
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import personal_ai_graph
from app.agent.state import new_agent_state
from app.config import logger
from app.models import CallLog
from app.telemetry import metrics_collector, trace_span
from app.voice.adapters import CartesiaTTSAdapter, DeepgramSTTAdapter

MAX_CHAT_HISTORY_MESSAGES = 40


class CallSession:
    """Har phone call ki apni isolated state, turn handling aur barge-in control."""

    def __init__(self, call_id: str, caller_number: str, user_id: int, stt_adapter: DeepgramSTTAdapter, tts_adapter: CartesiaTTSAdapter):
        self.call_id = call_id
        self.caller_number = caller_number
        self.user_id = user_id
        self.stt_adapter = stt_adapter
        self.tts_adapter = tts_adapter

        self.start_time = datetime.datetime.now(datetime.timezone.utc)
        self.turn_count = 0
        self.interruption_count = 0
        self.chat_history: List[Dict[str, str]] = []
        self.evidence_sources: List[Dict[str, str]] = []
        self.caller_messages: List[str] = []
        self.is_active = True
        self.status = "connected"

        self._active_turn_task: Optional[asyncio.Task] = None
        self._active_turn_id = 0
        self._is_speaking = False
        self._pending_response_text = ""

    def _append_history(self, role: str, content: str) -> None:
        self.chat_history.append({"role": role, "content": content})
        if len(self.chat_history) > MAX_CHAT_HISTORY_MESSAGES:
            self.chat_history = self.chat_history[-MAX_CHAT_HISTORY_MESSAGES:]

    async def get_greeting(self) -> str:
        greeting = "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you?"
        self._append_history("assistant", greeting)
        return greeting

    async def handle_barge_in(self, spoken_text: Optional[str] = None) -> Dict[str, Any]:
        cancelled = False
        self.interruption_count += 1
        self._active_turn_id += 1

        if self._active_turn_task and not self._active_turn_task.done():
            self._active_turn_task.cancel()
            try:
                await self._active_turn_task
            except (asyncio.CancelledError, Exception):
                pass
            cancelled = True

        self._active_turn_task = None
        self._is_speaking = False

        # Caller ne jitna suna utna history mein [interrupted] cue ke saath save rakho
        if spoken_text and spoken_text.strip():
            clean = f"{spoken_text.strip()} [interrupted]"
            if self.chat_history and self.chat_history[-1]["role"] == "assistant":
                self.chat_history[-1]["content"] = clean
            else:
                self._append_history("assistant", clean)
        elif self.chat_history and self.chat_history[-1]["role"] == "assistant":
            if not self.chat_history[-1]["content"].endswith("[interrupted]"):
                self.chat_history[-1]["content"] += " [interrupted]"
        elif self._pending_response_text:
            self._append_history("assistant", f"{self._pending_response_text[:80].strip()} [interrupted]")

        self._pending_response_text = ""
        return {
            "call_id": self.call_id,
            "interrupted": True,
            "cancelled_in_flight": cancelled,
            "interruption_count": self.interruption_count,
            "chat_history_len": len(self.chat_history),
        }

    async def _execute_turn(self, audio_bytes: bytes, db_session: AsyncSession, turn_id: int) -> Dict[str, Any]:
        t0 = datetime.datetime.now()

        with trace_span("speech_to_text", {"call_id": self.call_id}):
            transcript = await self.stt_adapter.transcribe(audio_bytes)
        self._append_history("user", transcript)
        if turn_id != self._active_turn_id:
            raise asyncio.CancelledError()

        state = new_agent_state(query=transcript, caller_phone=self.caller_number, call_id=self.call_id, chat_history=self.chat_history)
        with trace_span("agent_execution", {"call_id": self.call_id}):
            res = await personal_ai_graph.ainvoke(state, config={"configurable": {"db_session": db_session, "user_id": self.user_id}})
        if turn_id != self._active_turn_id:
            raise asyncio.CancelledError()

        if not res.get("evidence_valid", True):
            metrics_collector.record_unsupported_query()

        response_text = res.get("response_text", "I'm sorry, I encountered a brief issue. Could you repeat that?")
        self._pending_response_text, self._is_speaking = response_text, True

        cited_sources = res.get("cited_sources", [])
        logger.info(f"[{self.call_id}] Turn {self.turn_count} cited sources: {cited_sources}")
        for s in res.get("sources_used", []):
            if s not in self.evidence_sources:
                self.evidence_sources.append(s)

        if res.get("caller_message"):
            # A caller who pauses and goes on is heard again from the start, so keep the longer version only
            if self.caller_messages and res["caller_message"].startswith(self.caller_messages[-1]):
                self.caller_messages.pop()
            self.caller_messages.append(res["caller_message"])

        audio_out = await self.tts_adapter.synthesize(response_text)
        if turn_id != self._active_turn_id:
            raise asyncio.CancelledError()

        self._append_history("assistant", response_text)
        self._pending_response_text, self._is_speaking = "", False
        latency_ms = int((datetime.datetime.now() - t0).total_seconds() * 1000)
        metrics_collector.record_latency("time_to_first_spoken_response", float(latency_ms))

        return {
            "transcript": transcript,
            "response_text": response_text,
            "audio_bytes": audio_out,
            "evidence_used": res.get("sources_used", []),
            "caller_message": res.get("caller_message"),
            "audit_trail": res.get("audit_trail", []),
            "latency_ms": latency_ms,
            "is_safe": res.get("is_safe", True),
            "interrupted": False,
        }

    async def process_caller_audio(self, audio_bytes: bytes, db_session: AsyncSession, interrupt_active: bool = True) -> Dict[str, Any]:
        if interrupt_active and self._active_turn_task and not self._active_turn_task.done():
            await self.handle_barge_in()

        self.turn_count += 1
        self._active_turn_id += 1
        task = asyncio.create_task(self._execute_turn(audio_bytes, db_session, self._active_turn_id))
        self._active_turn_task = task
        try:
            return await task
        except asyncio.CancelledError:
            self._is_speaking = False
            return {
                "transcript": "",
                "response_text": "",
                "audio_bytes": b"",
                "evidence_used": [],
                "audit_trail": ["Turn interrupted by caller barge-in."],
                "latency_ms": 0,
                "is_safe": True,
                "interrupted": True,
            }
        finally:
            if self._active_turn_task is task:
                self._active_turn_task = None

    async def end_call(self, db_session: AsyncSession, status: str = "completed") -> None:
        if self._active_turn_task and not self._active_turn_task.done():
            self._active_turn_task.cancel()
            try:
                await self._active_turn_task
            except asyncio.CancelledError:
                pass
            self._active_turn_task = None

        self.is_active, self._is_speaking, self.status = False, False, status
        end_time = datetime.datetime.now(datetime.timezone.utc)
        duration = max(int((end_time - self.start_time).total_seconds()), 1)
        summary = f"Handled {self.turn_count} turn(s) ({self.interruption_count} interruption(s)). Sources referenced: {len(self.evidence_sources)}"
        if self.caller_messages:
            summary = f"Message from the caller: \"{' '.join(self.caller_messages)}\" {summary}"

        db_session.add(
            CallLog(
                user_id=self.user_id,
                call_id=self.call_id,
                caller_number=self.caller_number,
                call_start_time=self.start_time,
                call_end_time=end_time,
                duration_seconds=duration,
                call_status=self.status,
                turn_count=self.turn_count,
                agent_execution_summary=summary,
                evidence_source_references=json.dumps(self.evidence_sources),
            )
        )
        await db_session.commit()
        metrics_collector.record_call(status=self.status)
