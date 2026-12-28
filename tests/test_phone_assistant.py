import asyncio
import datetime
import json
import time

import numpy as np
import pytest
import websockets

from app.agent.nodes import gmail_agent_node, is_private_email
from app.models import EmailMessage
from phone_assistant import conversation
from phone_assistant.conversation import GOODBYE, GREETING, Conversation
from phone_assistant.text import is_goodbye, sentences, speakable, tidy_transcript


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


class FakeAudio:
    """Every sentence takes 0.3 seconds to play."""

    def __init__(self):
        self.ends = 0.0

    def read(self):
        time.sleep(0.002)
        return np.zeros(1)

    def play(self, samples, rate):
        self.ends = time.monotonic() + 0.3

    def seconds_left(self):
        return max(0.0, self.ends - time.monotonic())

    def stop_playing(self):
        self.ends = 0.0


class FakeEars:
    def __init__(self):
        self.caller_is_talking = False
        self.finished = []

    async def hear(self, text, talk_for=0.05):
        self.caller_is_talking = True
        await asyncio.sleep(talk_for)
        self.finished.append(text)
        self.caller_is_talking = False

    def feed(self, frame):
        return self.finished.pop(0) if self.finished else None

    def transcribe(self, speech):
        return speech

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
        self.ears, self.voice = FakeEars(), FakeVoice()

    async def _backend(self, socket):
        reply = None
        async for raw in socket:
            message = json.loads(raw)
            self.received.append(message)
            if message["type"] == "end_call":
                break
            if reply:
                reply.cancel()  # like the real backend, a new question cancels the old one
            reply = asyncio.create_task(self._reply(socket, message["text"]))

    async def _reply(self, socket, text):
        await asyncio.sleep(self.reply_after)
        await socket.send(json.dumps({"type": "response", "response_text": f"Answer to {text}. Second part."}))

    async def run(self, caller):
        async def still_connected():
            return self.connected

        async with websockets.serve(self._backend, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            talk = Conversation(FakeAudio(), self.ears, self.voice, f"http://127.0.0.1:{port}", "c1", "+91 98", still_connected, show=lambda _: None)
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
async def test_speaking_over_the_answer_tells_the_backend_what_was_heard():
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
        await call.ears.hear("Is he free")
        await asyncio.sleep(0.1)
        await call.ears.hear("tomorrow at 4 pm?")
        await until(lambda: "Second part." in call.voice.lines)
        await call.ears.hear("bye")

    call = Call(reply_after=0.4)
    await call.run(caller)
    assert [q["text"] for q in call.questions] == ["Is he free", "Is he free tomorrow at 4 pm?"]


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
