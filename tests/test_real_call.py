"""Lines from real phone calls that the assistant once got wrong."""
import datetime
import time

import dateutil.tz
import pytest
from sqlalchemy import select

from app.agent import nodes
from app.agent.when import find_asked_time
from app.models import CalendarEvent, CallLog, EmailMessage
from app.voice.session import CallSession
from phone_assistant.text import is_goodbye

UTC = datetime.timezone.utc
IST = dateutil.tz.gettz("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 28, 5, 57, tzinfo=IST)  # a Monday


@pytest.fixture
async def call(db_session, test_owner, monkeypatch):
    monkeypatch.setattr(nodes, "_now_local", lambda: NOW)
    start = datetime.datetime(2026, 12, 29, 21, 30, tzinfo=IST).astimezone(UTC)
    db_session.add(CalendarEvent(
        user_id=test_owner.id, event_id="e1", summary="Placement Ready", start_time=start,
        end_time=start + datetime.timedelta(hours=1), status="confirmed",
    ))
    db_session.add(EmailMessage(
        user_id=test_owner.id, message_id="m1", thread_id="m1", subject="Your weekly digest", sender_email="news@example.com",
        snippet="An update of the database course you can take", body_text="", received_at=datetime.datetime.now(UTC), category="Other",
    ))
    await db_session.commit()
    session = CallSession("real_call", "+910000000000", test_owner.id)

    async def say(text):
        return (await session.process_turn(text, db_session))["response_text"]

    say.session = session
    return say


@pytest.mark.asyncio
async def test_message_said_in_one_go(call):
    reply = await call("Can you take a message that uh update the D V of your database")
    assert reply.startswith(nodes.MESSAGE_TAKEN) and "update the D V of your database" in reply
    assert call.session.caller_messages == ["update the D V of your database"]


@pytest.mark.asyncio
async def test_message_after_a_pause_and_a_misheard_name(call):
    assert '"I will call him on Monday"' in await call("Can you take a message that? I will call him on Monday.")
    assert await call("Who is a pishak?") == nodes.WHO_HE_IS


@pytest.mark.asyncio
async def test_message_after_asking_for_it_is_saved_with_the_call(call, db_session):
    assert await call("Can you take a message for him?") == nodes.ASK_FOR_MESSAGE
    assert "call me back tomorrow at 5" in await call("Please call me back tomorrow at 5")
    await call.session.end_call(db_session)
    log = (await db_session.execute(select(CallLog))).scalars().first()
    assert 'Message from the caller: "Please call me back tomorrow at 5"' in log.agent_execution_summary


@pytest.mark.asyncio
@pytest.mark.parametrize("line", ["Miss.", "Okay.", "Okay. Okay, now you can hang up the call.", "Purple elephants dance", "When will he be back?", "Yes, thank you."])
async def test_unrelated_events_and_emails_are_not_read_out(call, line):
    reply = await call(line)
    assert "Placement" not in reply and "digest" not in reply


@pytest.mark.asyncio
async def test_yes_after_anything_else(call):
    await call("Tell him to call me.")
    assert await call("Yes.") == "Sure, go ahead."


@pytest.mark.asyncio
async def test_a_question_is_not_a_message(call):
    await call("Can you take a message?")
    assert "Placement Ready" in await call("Is he free tomorrow at 10 PM?")
    assert call.session.caller_messages == []


@pytest.mark.parametrize("query, message", [
    ("Tell him that I will call later.", "I will call later."),
    ("Please let him know the interview moved to 5.", "the interview moved to 5."),
    ("Can you leave a message for Abhishek?", ""),
    ("What did the recruiter tell him about the job?", None),
    ("Is he free tomorrow?", None),
])
def test_finds_the_message(query, message):
    assert nodes._find_message(query, "") == message


@pytest.mark.parametrize("query, earlier, day", [
    ("Saturday 4 pm", ["Was he free yesterday at 4 pm?"], 26),
    ("day after yesterday at Saturday 4 pm Was he free?", [], 26),
    ("Was he free on Saturday at 4 pm?", [], 26),
    ("day after yesterday at 4 pm was he free?", [], 26),
    ("yesterday at 4 pm was he free?", [], 27),
])
def test_past_days(query, earlier, day):
    assert find_asked_time(query, NOW, earlier).start == datetime.datetime(2026, 12, day, 16, 0, tzinfo=IST)


def test_a_bare_day_is_ahead_unless_the_talk_was_about_the_past():
    assert find_asked_time("Saturday 4 pm", NOW, ["Is he free tomorrow?"]).start.date() == datetime.date(2027, 1, 2)
    assert find_asked_time("Is he free on Saturday at 4 pm?", NOW, ["Was he free yesterday?"]).start.date() == datetime.date(2027, 1, 2)


@pytest.mark.asyncio
async def test_bare_day_and_time_is_answered(call):
    reply = await call("Saturday 4 pm")
    assert "Jan" in reply or "2" in reply
    assert "Placement" not in reply


@pytest.mark.asyncio
async def test_slow_gemini_does_not_hold_up_the_answer(call, monkeypatch):
    monkeypatch.setattr(nodes.settings, "GEMINI_API_KEY", "fake-key")
    monkeypatch.setattr(nodes, "generate_gemini_voice_response", lambda *a, **k: time.sleep(5) or "late")
    began = time.monotonic()
    assert "Placement Ready" in await call("Is he free tomorrow at 10 PM?")
    assert time.monotonic() - began < 4


@pytest.mark.parametrize("text, said, leaving", [
    ("Okay. Okay, now you can hang up the call.", "", True),
    ("You can cut the call now", "", True),
    ("Please don't hang up the call", "", False),
    ("No, thank you.", "Okay. Is there anything else I can help you with?", True),
    ("No.", "Is he the right person?", False),
    ("No, is he free on Monday?", "Is there anything else?", False),
])
def test_hanging_up(text, said, leaving):
    assert is_goodbye(text, said) is leaving


# The first call placed from the dashboard

@pytest.mark.asyncio
@pytest.mark.parametrize("line", ["Is Avish free at today 10 pm?", "No, uh tell me schedule if he is uh free at uh uh ten PM today night."])
async def test_free_or_busy_is_answered_at_once(call, monkeypatch, line):
    monkeypatch.setattr(nodes, "_now_local", lambda: NOW + datetime.timedelta(days=1))
    monkeypatch.setattr(nodes.settings, "GEMINI_API_KEY", "fake-key")
    monkeypatch.setattr(nodes, "generate_gemini_voice_response", lambda *a, **k: pytest.fail("no need to ask Gemini"))
    assert await call(line) == "Abhishek is likely busy at that time. His calendar has 'Placement Ready' today from 09:30 PM to 10:30 PM."


@pytest.mark.asyncio
async def test_who_is_abhishek(call):
    for line in ("So tell me who is your Vishekuma.", "Tell me who is Abishikwa.", "Who is he?"):
        assert await call(line) == nodes.WHO_HE_IS
    assert await call("Who is he meeting tomorrow?") != nodes.WHO_HE_IS


@pytest.mark.asyncio
async def test_yeah_after_the_greeting(call):
    assert await call("Yeah.") == "Sure, go ahead."


@pytest.mark.parametrize("heard, meant", [
    ("Is Avish free?", "Is Abhishek free?"), ("Does Abhisek have a meeting?", "Does Abhishek have a meeting?"),
    ("Is Rahul free?", "Is Rahul free?"), ("Did he finish the test?", "Did he finish the test?"), ("Is English okay?", "Is English okay?"),
    ("Is Monday free?", "Is Monday free?"),
])
def test_owner_name(heard, meant):
    assert nodes.hear_owner_name(heard) == meant


@pytest.mark.parametrize("query, hour, minute", [
    ("Is he free at uh nine PM today night?", 21, 0), ("is he free today at five?", 17, 0), ("today at four thirty pm", 16, 30),
])
def test_spoken_hours(query, hour, minute):
    asked = find_asked_time(query, NOW)
    assert (asked.kind, asked.start.date(), asked.start.hour, asked.start.minute) == ("moment", NOW.date(), hour, minute)


def test_number_words_that_are_not_times():
    asked = find_asked_time("Does he have one meeting today?", NOW)
    assert asked.kind == "days"
    asked = find_asked_time("Is he free from three to five pm today?", NOW)
    assert (asked.kind, asked.start.hour, asked.end.hour) == ("range", 15, 17)
