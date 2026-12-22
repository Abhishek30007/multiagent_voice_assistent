import datetime

import dateutil.tz
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import nodes
from app.agent.graph import personal_ai_graph
from app.agent.when import UnclearDate, find_asked_time
from app.models import CalendarEvent, SyncState, User

UTC = datetime.timezone.utc
IST = dateutil.tz.gettz("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 22, 22, 4, tzinfo=IST)  # a Tuesday


def ask_when(query, earlier=None, now=NOW):
    a = find_asked_time(query, now, earlier)
    return a and (a.kind, a.start.strftime("%Y-%m-%d %H:%M"), a.end.strftime("%Y-%m-%d %H:%M"))


@pytest.mark.parametrize("query, expected", [
    ("Is Abhishek free at 4 PM at 24th December ?", "2026-12-24 16:00"),
    ("Is he free on 24 December at 4?", "2026-12-24 16:00"),
    ("Is he free at 24 december 4 p.m.", "2026-12-24 16:00"),
    ("Is he free December 24th, 2026 at 4:30 PM", "2026-12-24 16:30"),
    ("free on the 24th of Dec at 16:00?", "2026-12-24 16:00"),
    ("free on the 24th at 4 pm?", "2026-12-24 16:00"),
    ("free on 24/12/2026 at 4 pm?", "2026-12-24 16:00"),
    ("free on 2026-12-24 at 4 pm?", "2026-12-24 16:00"),
    ("is he busy Thursday at 4 PM", "2026-12-24 16:00"),
    ("is he busy next tuesday at 4 PM", "2026-12-29 16:00"),
    ("day after tomorrow at 4 PM", "2026-12-24 16:00"),
    ("in 2 days at 4 o'clock", "2026-12-24 16:00"),
    ("5 January at 11 AM", "2027-01-05 11:00"),
    ("1st December at 11 AM", "2026-12-01 11:00"),
    ("tomorrow at 9 in the evening", "2026-12-23 21:00"),
    ("tomorrow at noon", "2026-12-23 12:00"),
    ("is he free at 9 AM?", "2026-12-23 09:00"),  # 9 AM today has passed
])
def test_moments(query, expected):
    kind, start, _ = ask_when(query)
    assert (kind, start) == ("moment", expected)


@pytest.mark.parametrize("query, expected", [
    ("what does he have on 24th December?", ("days", "2026-12-24 00:00", "2026-12-25 00:00")),
    ("what is on next week?", ("days", "2026-12-28 00:00", "2027-01-04 00:00")),
    ("free tomorrow between 3 and 5 pm?", ("range", "2026-12-23 15:00", "2026-12-23 17:00")),
    ("free on 24 dec from 11 to 1 pm?", ("range", "2026-12-24 11:00", "2026-12-24 13:00")),
    ("free tomorrow morning?", ("range", "2026-12-23 06:00", "2026-12-23 12:00")),
    ("is he busy tonight?", ("range", "2026-12-22 19:00", "2026-12-23 00:00")),
])
def test_ranges(query, expected):
    assert ask_when(query) == expected


@pytest.mark.parametrize("query", ["When is his round 2 interview?", "Any recent job emails?", "Is he available 24/7?", "He may call me"])
def test_no_day_or_time(query):
    assert ask_when(query) is None


def test_follow_up_keeps_the_day():
    assert ask_when("and at 5 PM?", ["hello", "Is he free on 24th December at 4 PM?"])[1] == "2026-12-24 17:00"


def test_impossible_date_is_not_guessed():
    with pytest.raises(UnclearDate):
        find_asked_time("free on 31 February?", NOW)


@pytest.fixture
async def ask(db_session: AsyncSession, test_owner: User, monkeypatch):
    monkeypatch.setattr(nodes, "_now_local", lambda: NOW.astimezone(nodes.OWNER_TZ))

    def event(name, start, end, all_day=False):
        db_session.add(CalendarEvent(
            user_id=test_owner.id, event_id=name, summary=name, status="confirmed", is_all_day=all_day, start_time=start, end_time=end,
        ))

    def ist(day, hour, minute=0):
        return datetime.datetime(2026, 12, day, hour, minute, tzinfo=IST).astimezone(UTC)

    event("Coding interview", ist(24, 16), ist(24, 16, 30))
    event("Evening class", ist(24, 22), ist(24, 23))
    # Stored the way sync stores an all-day event on 26 December
    event("Family trip", datetime.datetime(2026, 12, 26, tzinfo=UTC), datetime.datetime(2026, 12, 27, 23, 59, 59, tzinfo=UTC), True)
    synced = NOW.astimezone(UTC)
    db_session.add(SyncState(user_id=test_owner.id, service_name="calendar", created_at=synced, last_sync_completed_at=synced))
    await db_session.commit()

    async def _ask(query, history=()):
        return await personal_ai_graph.ainvoke(
            {"query": query, "call_id": "t", "chat_history": list(history), "retrieved_evidence": [], "audit_trail": []},
            config={"configurable": {"db_session": db_session, "user_id": test_owner.id}},
        )
    return _ask


async def test_named_date_finds_the_meeting(ask):
    res = await ask("Is Abhishek free at 4 PM at 24th December ?")
    assert res["calendar_check"]["status"] == "busy"
    assert "Coding interview" in res["response_text"]
    assert "Evening class" not in res["evidence_summary"]


@pytest.mark.parametrize("query", ["Is Abhishek free at 5 PM on 24th December?", "Is he free on 25 December?", "Is he free on 27th December?"])
async def test_empty_slot_is_reported_free(ask, query):
    res = await ask(query)
    assert res["calendar_check"]["status"] == "free"
    assert "appears to be free" in res["response_text"]


async def test_all_day_event_counts_on_its_own_day(ask):
    res = await ask("Is he free on 26th December at 11 AM?")
    assert res["calendar_check"]["status"] == "busy"
    assert "Family trip" in res["response_text"]


async def test_follow_up_question(ask):
    first = "Is he free on 24th December at 11 AM?"
    res = await ask("what about 4 PM?", [{"role": "user", "content": first}, {"role": "assistant", "content": "Yes."}, {"role": "user", "content": "what about 4 PM?"}])
    assert "Coding interview" in res["response_text"]


async def test_dates_beyond_the_synced_calendar_are_never_called_free(ask):
    res = await ask("Is he free on 24 June 2027 at 4 PM?")
    assert "can't see Abhishek's calendar" in res["response_text"]


async def test_impossible_date_asks_again(ask):
    res = await ask("Is he free on 31 February?")
    assert "day and month again" in res["response_text"]


async def test_unrelated_question_still_abstains(ask):
    res = await ask("What did Abhishek eat for dinner last night?")
    assert "don't have verified information" in res["response_text"]
