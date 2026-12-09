import asyncio
import datetime
import json
from typing import Dict, Any, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import personal_ai_graph
from app.models.call_log import CallLog
from app.voice.adapters.deepgram_stt import DeepgramSTTAdapter
from app.voice.adapters.cartesia_tts import CartesiaTTSAdapter
from app.core.logger import logger
from app.core.telemetry import metrics_collector, trace_span

MAX_CHAT_HISTORY_MESSAGES = 40


class CallSession:
    """Manages an individual phone call's lifecycle, turn-taking, barge-in, and state isolation."""

    def __init__(
        self,
        call_id: str,
        caller_number: str,
        user_id: int,
        stt_adapter: DeepgramSTTAdapter,
        tts_adapter: CartesiaTTSAdapter,
    ):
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
        self.is_active = True
        self.status = "connected"

        # Barge-in / active turn cancellation state
        self._active_turn_task: Optional[asyncio.Task] = None
        self._active_turn_id: int = 0
        self._is_speaking: bool = False
        self._pending_response_text: str = ""

    def _append_history(self, role: str, content: str) -> None:
        """Append a conversation message and cap RAM usage for long calls."""
        self.chat_history.append({"role": role, "content": content})
        if len(self.chat_history) > MAX_CHAT_HISTORY_MESSAGES:
            self.chat_history = self.chat_history[-MAX_CHAT_HISTORY_MESSAGES:]

    async def get_greeting(self) -> str:
        """Standard introductory greeting as an AI assistant."""
        greeting = "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you?"
        self._append_history("assistant", greeting)
        return greeting

    async def handle_barge_in(self, spoken_text: Optional[str] = None) -> Dict[str, Any]:
        """Interrupt any in-flight LLM/TTS turn and preserve truncated context in chat_history."""
        cancelled_in_flight = False
        self.interruption_count += 1
        self._active_turn_id += 1

        if self._active_turn_task and not self._active_turn_task.done():
            self._active_turn_task.cancel()
            try:
                await self._active_turn_task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning(f"[{self.call_id}] Error during cancelled turn cleanup: {exc}")
            cancelled_in_flight = True

        self._active_turn_task = None
        self._is_speaking = False

        # Preserve what the caller actually heard before interrupting instead of erasing history
        if spoken_text is not None and spoken_text.strip():
            clean_spoken = f"{spoken_text.strip()} [interrupted]"
            if self.chat_history and self.chat_history[-1]["role"] == "assistant":
                self.chat_history[-1]["content"] = clean_spoken
            else:
                self._append_history("assistant", clean_spoken)
        elif self.chat_history and self.chat_history[-1]["role"] == "assistant":
            last_content = self.chat_history[-1]["content"]
            if not last_content.endswith("[interrupted]"):
                self.chat_history[-1]["content"] = f"{last_content} [interrupted]"
        elif self._pending_response_text:
            self._append_history("assistant", f"{self._pending_response_text[:80].strip()} [interrupted]")

        self._pending_response_text = ""
        logger.info(
            f"[{self.call_id}] Barge-in processed (#{self.interruption_count}, "
            f"cancelled_in_flight={cancelled_in_flight})"
        )
        return {
            "call_id": self.call_id,
            "interrupted": True,
            "cancelled_in_flight": cancelled_in_flight,
            "interruption_count": self.interruption_count,
            "chat_history_len": len(self.chat_history),
        }

    async def _execute_turn(
        self,
        audio_bytes: bytes,
        db_session: AsyncSession,
        turn_id: int,
    ) -> Dict[str, Any]:
        """Run STT -> LangGraph -> TTS inside a cancellable turn task."""
        t0 = datetime.datetime.now()

        # 1. Speech-to-Text
        with trace_span("speech_to_text", {"call_id": self.call_id}):
            transcript = await self.stt_adapter.transcribe(audio_bytes)
        logger.info(f"[{self.call_id}] Caller Turn {self.turn_count}: '{transcript}'")
        self._append_history("user", transcript)

        if turn_id != self._active_turn_id:
            raise asyncio.CancelledError()

        # 2. Invoke LangGraph multi-agent workflow
        agent_input = {
            "query": transcript,
            "caller_phone": self.caller_number,
            "call_id": self.call_id,
            "chat_history": list(self.chat_history),
            "route": None,
            "needs_calendar": False,
            "needs_gmail": False,
            "retrieved_evidence": [],
            "evidence_valid": False,
            "evidence_summary": None,
            "is_safe": True,
            "safety_violations": [],
            "is_injection_attempt": False,
            "response_text": "",
            "sources_used": [],
            "audit_trail": [],
        }

        config = {
            "configurable": {
                "db_session": db_session,
                "user_id": self.user_id,
            }
        }
        with trace_span("agent_execution", {"call_id": self.call_id}):
            agent_result = await personal_ai_graph.ainvoke(agent_input, config=config)

        if turn_id != self._active_turn_id:
            raise asyncio.CancelledError()

        if not agent_result.get("evidence_valid", True):
            metrics_collector.record_unsupported_query()

        response_text = agent_result.get(
            "response_text",
            "I'm sorry, I encountered a brief issue. Could you repeat that?",
        )
        self._pending_response_text = response_text
        self._is_speaking = True

        # Record used sources
        for s in agent_result.get("sources_used", []):
            if s not in self.evidence_sources:
                self.evidence_sources.append(s)

        # 3. Text-to-Speech
        audio_response = await self.tts_adapter.synthesize(response_text)

        if turn_id != self._active_turn_id:
            raise asyncio.CancelledError()

        self._append_history("assistant", response_text)
        self._pending_response_text = ""
        self._is_speaking = False

        t1 = datetime.datetime.now()
        latency_ms = int((t1 - t0).total_seconds() * 1000)
        metrics_collector.record_latency("time_to_first_spoken_response", float(latency_ms))

        return {
            "transcript": transcript,
            "response_text": response_text,
            "audio_bytes": audio_response,
            "evidence_used": agent_result.get("sources_used", []),
            "audit_trail": agent_result.get("audit_trail", []),
            "latency_ms": latency_ms,
            "is_safe": agent_result.get("is_safe", True),
            "interrupted": False,
        }

    async def process_caller_audio(
        self,
        audio_bytes: bytes,
        db_session: AsyncSession,
        interrupt_active: bool = True,
    ) -> Dict[str, Any]:
        """Convert incoming caller audio to text, execute LangGraph agent, and synthesize speech."""
        if interrupt_active and self._active_turn_task and not self._active_turn_task.done():
            await self.handle_barge_in()

        self.turn_count += 1
        self._active_turn_id += 1
        turn_id = self._active_turn_id

        task = asyncio.create_task(self._execute_turn(audio_bytes, db_session, turn_id))
        self._active_turn_task = task

        try:
            return await task
        except asyncio.CancelledError:
            self._is_speaking = False
            logger.info(f"[{self.call_id}] Turn {self.turn_count} cancelled due to caller barge-in.")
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

    async def end_call(self, db_session: AsyncSession, status: str = "completed"):
        """Save call record and audit information to PostgreSQL upon call wrapup."""
        if self._active_turn_task and not self._active_turn_task.done():
            self._active_turn_task.cancel()
            try:
                await self._active_turn_task
            except asyncio.CancelledError:
                pass
            self._active_turn_task = None

        self.is_active = False
        self._is_speaking = False
        self.status = status
        end_time = datetime.datetime.now(datetime.timezone.utc)
        duration = int((end_time - self.start_time).total_seconds())

        summary = (
            f"Handled {self.turn_count} turn(s) "
            f"({self.interruption_count} interruption(s)). "
            f"Sources referenced: {len(self.evidence_sources)}"
        )

        call_record = CallLog(
            user_id=self.user_id,
            call_id=self.call_id,
            caller_number=self.caller_number,
            call_start_time=self.start_time,
            call_end_time=end_time,
            duration_seconds=max(duration, 1),
            call_status=self.status,
            turn_count=self.turn_count,
            agent_execution_summary=summary,
            evidence_source_references=json.dumps(self.evidence_sources),
        )
        db_session.add(call_record)
        await db_session.commit()
        metrics_collector.record_call(status=self.status)
        logger.info(f"[{self.call_id}] Call ended and logged in PostgreSQL: duration={duration}s, status={self.status}")
