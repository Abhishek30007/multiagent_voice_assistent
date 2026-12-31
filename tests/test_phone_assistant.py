import asyncio
import csv
import datetime
import json
import time

import numpy as np
import pytest
import websockets

from app.agent.nodes import gmail_agent_node, is_private_email
from app.models import EmailMessage
from phone_assistant import conversation, timing
from phone_assistant.conversation import GOODBYE, GREETING, Conversation
from phone_assistant.text import first_words_apart, is_goodbye, pause_that_ends, sentences, speakable, tidy_transcript


def test_transcript_times_match_what_the_calendar_agent_reads():
    assert tidy_transcript("Is he free from 4 p.m. to 5.30 p.m.?") == "Is he free from 4 pm to 5:30 pm?"


def test_speakable_text():
    assert speakable("from 04:00 PM to 05:30 PM") == "from 4 PM to 5:30 PM"
    assert speakable("at 10:00 AM") == "at 10 AM"
    assert speakable("from HackerRank <team@hackerrank.com>.") == "from HackerRank."


def test_sentences_keep_times_together():
    assert sentences("He is busy at 4 p.m. today. Can I help?") == ["He is busy at 4 p.m. today.", "Can I help?"]


def test_goodbye_only_when_the_caller_is_leaving():
    assert is_goodbye("Okay, thank you, bye.")
    assert not is_goodbye("Did he say when he will be back in the office?")


@pytest.mark.parametrize("record", [
    {"subject": "Your OTP is 445566"},
    {"subject": "Reset your password"},
    {"snippet": "Rs 500 debited from A/C 1234"},
    {"subject": "Hello", "sender": "HDFC Bank <alerts@hdfcbank.net>"},
])
def test_private_emails_are_recognized(record):
    assert is_private_email(record)


def test_ordinary_email_is_not_private():
    assert not is_private_email({"subject": "Python online assessment", "sender": "HackerRank <team@hackerrank.com>", "snippet": "Complete your test"})


@pytest.mark.asyncio
async def test_private_emails_never_reach_the_answer(db_session, test_owner):
    now = datetime.datetime.now(datetime.timezone.utc)
    private = [("Your OTP for the assessment", f"p{i}", 0) for i in range(6)]
    for subject, message_id, days in [*private, ("Python online assessment", "ok", 1)]:
        db_session.add(EmailMessage(
            user_id=test_owner.id, message_id=message_id, thread_id=message_id, subject=subject, sender_email="a@example.com",
            snippet="", body_text="", received_at=now - datetime.timedelta(days=days), category="Assessment",
        ))
    await db_session.commit()
    result = await gmail_agent_node({"query": "any assessment email?"}, {"configurable": {"db_session": db_session, "user_id": test_owner.id}})
    assert [e["id"] for e in result["retrieved_evidence"]] == ["ok"]


@pytest.fixture(autouse=True)
def own_times_file(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "FILE", tmp_path / "times.csv")


class FakeAudio:
    """Every sentence takes 0.3 seconds to play."""

    def __init__(self):
        self.ends = 0.0
        self.began = None

    def read(self):
        time.sleep(0.002)
        return np.zeros(1)

    def behind(self):
        return 0.0

    def play(self, samples, rate):
        self.began = time.monotonic()
        self.ends = self.began + 0.3

    def seconds_left(self):
        return max(0.0, self.ends - time.monotonic())

    def stop_playing(self):
        self.ends = 0.0


class FakeEars:
    turn_is_too_long = False

    def __init__(self):
        self.caller_is_talking = self.in_turn = self.just_paused = False
        self.words, self.quiet_since = "", None

    async def hear(self, text, talk_for=0.05):
        """The caller says this and then is quiet. A second call soon after goes on with the same turn."""
        self.caller_is_talking = self.in_turn = True
        self.quiet_since = None
        await asyncio.sleep(talk_for)
        self.words = f"{self.words} {text}".strip()
        self.caller_is_talking, self.quiet_since, self.just_paused = False, time.monotonic(), True

    @property
    def quiet_for(self):
        return time.monotonic() - self.quiet_since if self.quiet_since else 0.0

    def feed(self, frame):
        paused, self.just_paused = self.just_paused, False
        return paused

    def turn_so_far(self):
        return self.words, self.quiet_for

    def end_turn(self):
        self.in_turn, self.words = False, ""

    def transcribe(self, sound):
        return sound

    def reset(self):
        pass


class FakeVoice:
    def __init__(self):
        self.lines = []

    def say(self, text):
        self.lines.append(text)
        return np.zeros(300, dtype=np.float32), 1000


class Call:
    """A conversation against a small stand-in for the backend's voice socket."""

    def __init__(self, reply_after=0.0):
        self.reply_after, self.received, self.connected = reply_after, [], True
        self.shown = []
        self.ears, self.voice = FakeEars(), FakeVoice()

    async def _backend(self, socket):
        reply = None
        async for raw in socket:
            message = json.loads(raw)
            self.received.append(message)
            if message["type"] == "end_call":
                break
            if reply and message["type"] == "utterance":
                reply.cancel()  # like the real backend, a new question cancels the old one
            if message["type"] == "utterance":
                reply = asyncio.create_task(self._reply(socket, message["text"], len(self.questions)))

    async def _reply(self, socket, text, number):
        await asyncio.sleep(self.reply_after)
        await socket.send(json.dumps({"type": "response", "turn_seq": number, "route": "calendar", "response_text": f"Answer to {text}. Second part."}))

    async def run(self, caller):
        async def still_connected():
            return self.connected

        async with websockets.serve(self._backend, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            talk = Conversation(FakeAudio(), self.ears, self.voice, f"http://127.0.0.1:{port}", "c1", "+91 98", still_connected, show=self.shown.append)
            script = asyncio.create_task(caller(self, talk))
            reason = await asyncio.wait_for(talk.run(), 10)
            await script
            return reason

    @property
    def questions(self):
        return [m for m in self.received if m["type"] == "utterance"]


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_greets_answers_and_says_goodbye():
    async def caller(call, talk):
        await until(lambda: GREETING.startswith(call.voice.lines[0]) if call.voice.lines else False)
        await until(lambda: not talk.is_speaking)
        await call.ears.hear("Is he free?")
        await until(lambda: "Second part." in call.voice.lines and not talk.is_speaking)
        await call.ears.hear("Thanks, bye.")

    call = Call()
    assert await call.run(caller) == "goodbye"
    assert call.questions == [{"type": "utterance", "text": "Is he free?"}]
    assert call.voice.lines[-1] == sentences(GOODBYE)[-1]
    assert call.received[-1] == {"type": "end_call"}


@pytest.mark.asyncio
async def test_speaking_over_the_answer_tells_the_backend_what_was_heard(monkeypatch):
    monkeypatch.setattr(conversation, "NOT_HEARD_YET", 0.1)

    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("First")
        await until(lambda: talk.said.startswith("Answer to First. Second"))
        await call.ears.hear("Wait")
        await until(lambda: "Answer to Wait." in call.voice.lines)
        await call.ears.hear("bye")

    call = Call()
    await call.run(caller)
    assert call.questions[1]["text"] == "Wait"
    assert call.questions[1]["spoken_text"].startswith("Answer to First.")


@pytest.mark.asyncio
async def test_a_question_said_in_two_parts_is_asked_as_one():
    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("Is he free?")
        await asyncio.sleep(0.6)
        await call.ears.hear("Tomorrow at 4 pm?")
        await until(lambda: "Second part." in call.voice.lines)
        await call.ears.hear("bye")

    call = Call(reply_after=1.0)
    await call.run(caller)
    assert call.questions == [
        {"type": "utterance", "text": "Is he free?"},
        {"type": "utterance", "text": "Is he free? Tomorrow at 4 pm?", "replaces": True},
    ]
    assert "Assistant: Answer to Is he free?. Second part." not in call.shown


@pytest.mark.asyncio
async def test_a_noise_does_not_cut_the_answer_short():
    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("First")
        await until(lambda: "Answer to First." in call.voice.lines and talk.is_speaking)
        await call.ears.hear("")
        await until(lambda: talk.said.endswith("Second part."))
        await call.ears.hear("bye")

    call = Call()
    await call.run(caller)
    assert len(call.questions) == 1


@pytest.mark.asyncio
async def test_stops_when_the_caller_hangs_up(monkeypatch):
    monkeypatch.setattr(conversation, "CHECK_CALL_EVERY", 0.05)

    async def caller(call, talk):
        await until(lambda: call.voice.lines)
        call.connected = False

    assert await Call().run(caller) == "the caller hung up"


@pytest.mark.asyncio
async def test_silent_caller_is_asked_once_then_the_call_ends(monkeypatch):
    monkeypatch.setattr(conversation, "SILENCE_PROMPT", 0.2)
    monkeypatch.setattr(conversation, "SILENCE_HANG_UP", 0.2)

    async def caller(call, talk):
        pass

    call = Call()
    assert await call.run(caller) == "goodbye"
    assert call.voice.lines.count(conversation.STILL_THERE) == 1


@pytest.mark.asyncio
async def test_a_short_pause_does_not_end_the_question():
    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("Is he free on")
        await asyncio.sleep(0.8)
        await call.ears.hear("Friday?")
        await until(lambda: "Second part." in call.voice.lines)
        await call.ears.hear("bye")

    call = Call()
    await call.run(caller)
    assert [q["text"] for q in call.questions] == ["Is he free on Friday?"]


@pytest.mark.asyncio
async def test_the_answer_is_ready_before_the_pause_is_over():
    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("Is he free?")
        await until(lambda: "Answer to Is he free?." in call.voice.lines)
        assert talk.ears.in_turn and not talk.is_speaking  # prepared, but the caller may still go on
        await call.ears.hear("Tomorrow?")
        await until(lambda: talk.said.startswith("Answer to"))
        await call.ears.hear("bye")

    call = Call()
    await call.run(caller)
    assert [q["text"] for q in call.questions] == ["Is he free?", "Is he free? Tomorrow?"]
    assert call.questions[1]["replaces"] is True
    assert not [line for line in call.shown if line == "Assistant: Answer to Is he free?. Second part."]


@pytest.mark.asyncio
async def test_going_on_just_after_the_answer_starts_asks_the_whole_question():
    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("Is he free tomorrow?")
        await until(lambda: talk.is_answering and talk.is_speaking)
        await call.ears.hear("At 5 PM?")
        await until(lambda: talk.said.startswith("Answer to Is he free tomorrow? At 5 PM?."))
        await until(lambda: not talk.is_speaking)
        await call.ears.hear("bye")

    call = Call()
    await call.run(caller)
    assert call.questions[1] == {"type": "utterance", "text": "Is he free tomorrow? At 5 PM?", "replaces": True}


@pytest.mark.asyncio
async def test_answer_times_are_saved(tmp_path, monkeypatch):
    file = tmp_path / "logs" / "answer_times.csv"
    monkeypatch.setattr(timing, "FILE", file)

    async def caller(call, talk):
        await until(lambda: call.voice.lines and not talk.is_speaking)
        await call.ears.hear("Is he free?")
        await until(file.exists)
        await call.ears.hear("bye")

    call = Call()
    await call.run(caller)
    (row,) = csv.DictReader(file.open(encoding="utf-8"))
    assert row["kind"] == "calendar" and row["gemini"] == "0" and row["real_call"] == "1"
    assert 550 <= int(row["turn_over"]) <= int(row["first_sound"]) <= 1000
    assert int(row["words_known"]) <= int(row["voice_ready"]) < int(row["turn_over"])
    assert [m["answer_ms"] for m in call.received if m["type"] == "timing"] == [int(row["first_sound"])]
    report = timing.report()
    assert "Real calls" in report and "calendar" in report and "100%" in report


@pytest.mark.parametrize("text,pause", [
    ("Is he free tomorrow at 5 PM?", 0.55), ("Where is he?", 0.55), ("Yes.", 0.75), ("I want to leave a message.", 0.75), ("I want to know.", 1.0),
    ("Is he free on?", 1.0), ("Is he available at.", 1.0), ("I want to talk to him about", 1.0), ("Can you tell me if he", 1.0), ("Uh", 1.0), ("", 0.0),
])
def test_pause_that_ends_a_turn(text, pause):
    assert pause_that_ends(text) == pause


def test_the_first_words_of_a_long_answer_come_first():
    long = "Abhishek has built 6 main projects: MediPal, Tripwire, CelebrateMate and Hybrid RAG Search."
    assert first_words_apart([long, "Next."]) == ["Abhishek has built 6 main projects:", "MediPal, Tripwire, CelebrateMate and Hybrid RAG Search.", "Next."]
    assert first_words_apart(["He is free."]) == ["He is free."]


@pytest.mark.asyncio
async def test_the_backend_forgets_a_question_that_was_not_finished(db_session, test_owner):
    from app.voice.session import CallSession

    session = CallSession("c1", "+91", test_owner.id)
    await session.process_turn("Hello", db_session)
    before = list(session.chat_history)
    session.remember_before_turn()
    await session.process_turn("Tell him to call me", db_session)
    assert session.caller_messages and session.turn_count == 2
    await session.forget_last_turn()
    assert (session.chat_history, session.caller_messages, session.turn_count, session.interruption_count) == (before, [], 1, 0)
