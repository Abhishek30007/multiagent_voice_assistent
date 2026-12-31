"""One phone conversation: listens, asks the project's agents through the backend, and speaks their answer.

To answer quickly, the work starts in the caller's pause, before it is certain that they have finished: their words are
written down, the backend is asked, and the voice is prepared. If they go on talking, that answer is thrown away.
"""
import asyncio
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import websockets

from phone_assistant import timing
from phone_assistant.text import SENTENCE_DONE, first_words_apart, is_goodbye, pause_that_ends, sentences

GREETING = "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you?"
ONE_MOMENT = "One moment, please."
SORRY = "Sorry, I had a problem with that. Could you say it again?"
STILL_THERE = "Are you still there?"
GOODBYE = "Thank you for calling. Goodbye."

SLOW_REPLY = 2.5  # seconds before saying "One moment"
NOT_HEARD_YET = 0.8  # a caller who speaks this soon after an answer starts is still finishing their question
SILENCE_PROMPT = 15.0
SILENCE_HANG_UP = 12.0
LONGEST_CALL = 15 * 60
CHECK_CALL_EVERY = 2.0


@dataclass
class Draft:
    """What the caller has said up to a pause. They may still go on."""
    watch: timing.Stopwatch
    text: str | None = None
    forced: bool = False  # they talk without a pause, so what they said so far is answered


class Conversation:
    def __init__(self, audio, ears, voice, backend: str, call_id: str, caller: str, still_connected, show=print, greeting: str = GREETING, real_call: bool = True):
        self.greeting = greeting
        self.audio, self.ears, self.voice, self.show = audio, ears, voice, show
        self.call_id, self.real_call = call_id, real_call
        self.url = f"{backend.replace('http', 'ws', 1)}/api/v1/voice/ws/{quote(call_id)}?caller_number={quote(caller[:64])}"
        self.still_connected = still_connected
        self.socket = None
        self.speaking: asyncio.Task | None = None
        self.said = ""  # what the caller has heard of the current answer
        self.unsaid: list[str] = []
        self.is_answering = False  # it is speaking an answer, not a phrase such as "One moment"
        self.interrupted = False  # the caller spoke over the assistant
        self.draft: Draft | None = None
        self.hearing = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()
        self.problem: BaseException | None = None  # what went wrong in one of them
        self.unanswered = ""  # finished turns of the caller that have had no answer yet
        self.sent = ""  # the question the backend has, while the caller has not heard its answer
        self.questions = 0  # sent in this call; the backend counts them too
        self.reply: dict | None = None
        self.first_part: asyncio.Task | None = None  # the voice for the start of the reply
        self.asked_at: float | None = None
        self.quiet_since = time.monotonic()
        self.prompted = False
        self.leaving = False

    def _background(self, work) -> asyncio.Task:
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            self.problem = task.exception()

    # Speaking

    def speak(self, text: str) -> None:
        self._start(sentences(text))

    def _start(self, parts: list[str], first: asyncio.Task | None = None, watch: timing.Stopwatch | None = None, is_answer: bool = False) -> None:
        self._stop()
        self.said, self.unsaid, self.interrupted = "", list(parts), False
        self.is_answering = is_answer
        self.speaking = asyncio.create_task(self._speak(first, watch))

    def _stop(self) -> None:
        if self.speaking and not self.speaking.done():
            self.speaking.cancel()
        self.speaking = None
        self.audio.stop_playing()

    async def _speak(self, upcoming: asyncio.Task | None, watch: timing.Stopwatch | None) -> None:
        began = None
        while self.unsaid:
            part = self.unsaid[0]
            samples, rate = await (upcoming or asyncio.to_thread(self.voice.say, part))
            self.audio.play(samples, rate)
            # Prepare the next sentence while this one plays, so there is no gap between them.
            upcoming = asyncio.create_task(asyncio.to_thread(self.voice.say, self.unsaid[1])) if len(self.unsaid) > 1 else None
            length = max(len(samples) / rate, 0.01)
            before, words = self.said, part.split()
            began = began or time.monotonic()
            while (left := self.audio.seconds_left()) > 0:
                self.said = f"{before} {' '.join(words[: int(len(words) * (1 - left / length))])}".strip()
                if watch and self.audio.began:
                    self._answered(watch, self.audio.began)
                    watch = None
                if self.is_answering and time.monotonic() - began > NOT_HEARD_YET:
                    self.unanswered = self.sent = ""
                await asyncio.sleep(0.03)
            self.said = f"{before} {part}".strip()
            self.unsaid.pop(0)
        if self.is_answering:
            self.unanswered = self.sent = ""

    @property
    def is_speaking(self) -> bool:
        return self.speaking is not None and not self.speaking.done()

    def _answered(self, watch: timing.Stopwatch, at: float) -> None:
        watch.mark("first_sound", at)
        self.show(f"   (answered {watch.steps['first_sound'] / 1000:.2f}s after their last word)")
        self._background(asyncio.to_thread(timing.save, watch, self.call_id, self.real_call))
        self._background(self._send({"type": "timing", "answer_ms": watch.steps["first_sound"]}))

    # Listening

    async def _send(self, message: dict) -> None:
        try:
            await self.socket.send(json.dumps(message))
        except websockets.ConnectionClosed:
            pass  # _talk notices it

    def _caller_paused(self, forced: bool = False) -> None:
        sound, since_last_word = self.ears.turn_so_far()
        last_word = time.monotonic() - self.audio.behind() - since_last_word
        self.draft = Draft(timing.Stopwatch(last_word), forced=forced)
        self.draft.watch.mark("pause_noticed")
        self._background(self._write_down(self.draft, sound))

    async def _write_down(self, draft: Draft, sound) -> None:
        async with self.hearing:
            if draft is not self.draft:
                return  # the caller went on, and a longer version is waiting
            text = await asyncio.to_thread(self.ears.transcribe, sound)
        if draft is not self.draft:
            return
        draft.text = text
        draft.watch.mark("words_known")
        sounds_complete = 0 < pause_that_ends(text) <= SENTENCE_DONE
        if sounds_complete and self.ears.quiet_for and not is_goodbye(text, self.said):
            await self._ask(draft)

    async def _ask(self, draft: Draft) -> None:
        question = f"{self.unanswered} {draft.text}".strip()
        if question == self.sent:
            return
        message = {"type": "utterance", "text": question}
        if self.sent:
            message["replaces"] = True  # the caller never heard an answer to the shorter version
        elif self.interrupted:
            message["spoken_text"] = self.said or "..."
        self.sent = question
        self.questions += 1
        self.reply = self.first_part = None
        await self._send(message)

    async def _turn_is_over(self, draft: Draft) -> None:
        self.ears.end_turn()
        self.draft = None
        self.quiet_since, self.prompted = time.monotonic(), False
        text = draft.text
        if not re.search(r"\w", text):
            if self.interrupted and self.unsaid:  # a cough or a noise, so carry on with the answer
                self._start(self.unsaid, is_answer=self.is_answering)
            return
        self.show(f"Caller: {text}")
        if is_goodbye(text, self.said):
            self.leaving = True
            self.speak(GOODBYE)
            return
        draft.watch.mark("turn_over")
        await self._ask(draft)
        # If the caller goes on before the answer, both parts are asked as one question.
        self.unanswered = self.sent
        self.asked_at, self.watch = time.monotonic(), draft.watch
        self._answer_if_ready()

    async def _receive(self, socket) -> None:
        async for raw in socket:
            message = json.loads(raw)
            if message["type"] not in ("response", "error") or message.get("turn_seq", self.questions) != self.questions:
                continue
            self.reply = message
            self.answer_known = time.monotonic()
            self.parts = first_words_apart(sentences(message.get("response_text") or SORRY))
            self.first_part = self._background(self._prepare(self.parts[0]))
            self._answer_if_ready()

    async def _prepare(self, part: str):
        made = await asyncio.to_thread(self.voice.say, part)
        self.voice_ready = time.monotonic()
        return made

    def _answer_if_ready(self) -> None:
        """Speaks the answer once the caller has finished and the assistant is not saying something else."""
        if not (self.asked_at and self.reply) or self.leaving or self.ears.in_turn or self.is_speaking:
            return
        watch, reply = self.watch, self.reply
        watch.kind, watch.gemini = reply.get("route") or "", bool(reply.get("gemini"))
        watch.mark("answer_known", self.answer_known)
        self.show(f"Assistant: {reply.get('response_text') or SORRY}")
        self.asked_at = self.reply = None
        self._start(self.parts, self._background(self._voice_for(watch, self.first_part)), watch, is_answer=True)

    async def _voice_for(self, watch: timing.Stopwatch, first_part: asyncio.Task):
        made = await first_part
        watch.mark("voice_ready", self.voice_ready)
        return made

    def _handle_silence(self) -> None:
        now = time.monotonic()
        if self.is_speaking or self.ears.in_turn or self.asked_at:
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
            self.socket = socket
            receiver = asyncio.create_task(self._receive(socket))
            watcher = asyncio.create_task(self._watch_call())
            try:
                return await self._talk(receiver, watcher)
            finally:
                self._stop()
                receiver.cancel()
                watcher.cancel()
                try:
                    await socket.send(json.dumps({"type": "end_call"}))
                    await asyncio.wait_for(socket.wait_closed(), 5)
                except (websockets.ConnectionClosed, TimeoutError):
                    pass

    async def _watch_call(self) -> None:
        """Ends when the caller has hung up. It runs beside the conversation, because looking at Phone Link takes a while."""
        missing = 0
        while missing < 2:  # Phone Link redraws its window at times, so believe it only the second time in a row
            await asyncio.sleep(CHECK_CALL_EVERY)
            missing = 0 if await self.still_connected() else missing + 1

    async def _talk(self, receiver, watcher) -> str:
        started = time.monotonic()
        self.show(f"Assistant: {self.greeting}")
        self.speak(self.greeting)
        said_wait = False
        while True:
            paused = self.ears.feed(await asyncio.to_thread(self.audio.read))
            now = time.monotonic()
            if self.leaving:
                if not self.is_speaking:
                    return "goodbye"
                continue
            if self.ears.caller_is_talking and self.is_speaking:
                self._stop()
                self.interrupted = True
            if self.problem:
                raise self.problem
            if paused:
                self._caller_paused()
            elif self.ears.turn_is_too_long and not (self.draft and self.draft.forced):
                self._caller_paused(forced=True)
            draft, quiet = self.draft, self.ears.quiet_for
            if draft and draft.text is not None and (draft.forced or (quiet and quiet >= pause_that_ends(draft.text))):
                said_wait = False
                await self._turn_is_over(draft)
            self._answer_if_ready()
            if self.asked_at and not said_wait and now - self.asked_at > SLOW_REPLY and not self.is_speaking and not self.ears.in_turn:
                said_wait = True
                self.speak(ONE_MOMENT)
            self._handle_silence()
            if receiver.done():
                return "the backend stopped"
            if watcher.done():
                watcher.result()
                return "the caller hung up"
            if now - started > LONGEST_CALL:
                self.leaving = True
                self.speak(GOODBYE)
