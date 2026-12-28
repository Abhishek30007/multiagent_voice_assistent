"""One phone conversation: listens, asks the project's agents through the backend, and speaks their answer."""
import asyncio
import json
import re
import time
from urllib.parse import quote

import websockets

from phone_assistant.text import is_goodbye, sentences

GREETING = "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you?"
ONE_MOMENT = "One moment, please."
SORRY = "Sorry, I had a problem with that. Could you say it again?"
STILL_THERE = "Are you still there?"
GOODBYE = "Thank you for calling. Goodbye."

SLOW_REPLY = 2.5  # seconds before saying "One moment"
SILENCE_PROMPT = 15.0
SILENCE_HANG_UP = 12.0
LONGEST_CALL = 15 * 60
CHECK_CALL_EVERY = 2.0


class Conversation:
    def __init__(self, audio, ears, voice, backend: str, call_id: str, caller: str, still_connected, show=print, greeting: str = GREETING):
        self.greeting = greeting
        self.audio, self.ears, self.voice, self.show = audio, ears, voice, show
        self.url = f"{backend.replace('http', 'ws', 1)}/api/v1/voice/ws/{quote(call_id)}?caller_number={quote(caller[:64])}"
        self.still_connected = still_connected
        self.replies: asyncio.Queue = asyncio.Queue()
        self.speaking: asyncio.Task | None = None
        self.said = ""  # what the caller has heard of the current answer
        self.unsaid: list[str] = []
        self.cut_off = False  # the caller spoke over the current answer
        self.unanswered = ""  # what the caller asked and has had no answer to yet
        self.asked_at: float | None = None
        self.quiet_since = time.monotonic()
        self.prompted = False
        self.leaving = False

    # Speaking

    def speak(self, text: str) -> None:
        self._start(sentences(text))

    def _start(self, parts: list[str]) -> None:
        self._stop()
        self.said, self.unsaid, self.cut_off = "", list(parts), False
        self.speaking = asyncio.create_task(self._speak())

    def _stop(self) -> None:
        if self.speaking and not self.speaking.done():
            self.speaking.cancel()
        self.speaking = None
        self.audio.stop_playing()

    async def _speak(self) -> None:
        upcoming = None
        while self.unsaid:
            part = self.unsaid[0]
            samples, rate = await (upcoming or asyncio.to_thread(self.voice.say, part))
            # Prepare the next sentence while this one plays, so there is no gap between them.
            upcoming = asyncio.create_task(asyncio.to_thread(self.voice.say, self.unsaid[1])) if len(self.unsaid) > 1 else None
            length = max(len(samples) / rate, 0.01)
            self.audio.play(samples, rate)
            before, words = self.said, part.split()
            while (left := self.audio.seconds_left()) > 0:
                self.said = f"{before} {' '.join(words[: int(len(words) * (1 - left / length))])}".strip()
                await asyncio.sleep(0.03)
            self.said = f"{before} {part}".strip()
            self.unsaid.pop(0)

    @property
    def is_speaking(self) -> bool:
        return self.speaking is not None and not self.speaking.done()

    # Listening

    def _caller_interrupts(self) -> None:
        self._stop()
        self.cut_off = True

    async def _caller_said(self, text: str, socket) -> None:
        self.quiet_since, self.prompted = time.monotonic(), False
        if not re.search(r"\w", text):
            if self.cut_off and self.unsaid:  # a cough or a noise, so carry on with the answer
                self._start(self.unsaid)
            return
        self.show(f"Caller: {text}")
        if is_goodbye(text, self.said):
            self.leaving = True
            self.speak(GOODBYE)
            return
        # The caller paused in the middle of a question: ask it as one.
        self.unanswered = f"{self.unanswered} {text}".strip()
        message = {"type": "utterance", "text": self.unanswered}
        if self.cut_off:
            message["spoken_text"] = self.said or "..."
        self.cut_off = False
        self.asked_at = time.monotonic()
        await socket.send(json.dumps(message))

    async def _receive(self, socket) -> None:
        async for raw in socket:
            message = json.loads(raw)
            if message["type"] in ("response", "error"):
                await self.replies.put(message)

    def _answer(self, message: dict) -> None:
        text = message.get("response_text") or SORRY
        waited = time.monotonic() - self.asked_at if self.asked_at else 0
        self.asked_at, self.unanswered = None, ""
        self.show(f"Assistant: {text}   ({waited:.1f}s)")
        self.speak(text)

    def _handle_silence(self) -> None:
        now = time.monotonic()
        if self.is_speaking or self.ears.caller_is_talking or self.asked_at:
            self.quiet_since = now
        elif not self.prompted and now - self.quiet_since > SILENCE_PROMPT:
            self.prompted, self.quiet_since = True, now
            self.speak(STILL_THERE)
        elif self.prompted and now - self.quiet_since > SILENCE_HANG_UP:
            self.leaving = True
            self.speak(GOODBYE)

    async def run(self) -> str:
        """Talks until someone hangs up. Returns why the call ended."""
        self.ears.reset()
        async with websockets.connect(self.url) as socket:
            receiver = asyncio.create_task(self._receive(socket))
            try:
                return await self._talk(socket, receiver)
            finally:
                self._stop()
                receiver.cancel()
                try:
                    await socket.send(json.dumps({"type": "end_call"}))
                    await asyncio.wait_for(socket.wait_closed(), 5)
                except (websockets.ConnectionClosed, TimeoutError):
                    pass

    async def _talk(self, socket, receiver) -> str:
        started = checked = time.monotonic()
        missing = 0
        self.show(f"Assistant: {self.greeting}")
        self.speak(self.greeting)
        said_wait = False
        while True:
            speech = self.ears.feed(await asyncio.to_thread(self.audio.read))
            now = time.monotonic()
            if self.leaving:
                if not self.is_speaking:
                    return "goodbye"
                continue
            if self.ears.caller_is_talking and self.is_speaking:
                self._caller_interrupts()
            if speech is not None:
                said_wait = False
                await self._caller_said(await asyncio.to_thread(self.ears.transcribe, speech), socket)
            if not self.ears.caller_is_talking and not self.is_speaking and not self.replies.empty():
                self._answer(self.replies.get_nowait())
            if self.asked_at and not said_wait and now - self.asked_at > SLOW_REPLY and not self.is_speaking:
                said_wait = True
                self.speak(ONE_MOMENT)
            self._handle_silence()
            if receiver.done():
                return "the backend stopped"
            if now - started > LONGEST_CALL:
                self.leaving = True
                self.speak(GOODBYE)
            if now - checked > CHECK_CALL_EVERY:
                checked = now
                # Phone Link redraws its window at times, so believe it only the second time in a row.
                missing = 0 if await self.still_connected() else missing + 1
                if missing >= 2:
                    return "the caller hung up"
