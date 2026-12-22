import datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import nodes
from app.agent.graph import personal_ai_graph
from app.models import CalendarEvent, User

UTC = datetime.timezone.utc


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    # 22 Dec 2026, 9:50 PM India time
    now = datetime.datetime(2026, 12, 22, 16, 20, tzinfo=UTC)
    monkeypatch.setattr(nodes, "_now_local", lambda: now.astimezone(nodes.OWNER_TZ))


@pytest.fixture
async def dec_23(db_session: AsyncSession, test_owner: User):
    """A day with three events, stored in UTC: 3:00-3:30, 4:30-5:30 and 10-11 PM IST."""
    for name, start, end in (
        ("Intro call", (9, 30), (10, 0)),
        ("First round interview", (11, 0), (12, 0)),
        ("Evening class", (16, 30), (17, 30)),
    ):
        db_session.add(CalendarEvent(
            user_id=test_owner.id, event_id=name, summary=name, status="confirmed",
            start_time=datetime.datetime(2026, 12, 23, *start, tzinfo=UTC),
            end_time=datetime.datetime(2026, 12, 23, *end, tzinfo=UTC),
        ))
    await db_session.commit()

    async def ask(query):
        return await personal_ai_graph.ainvoke(
            {"query": query, "call_id": "tz", "chat_history": [], "retrieved_evidence": [], "audit_trail": []},
            config={"configurable": {"db_session": db_session, "user_id": test_owner.id}},
        )
    return ask


async def test_3pm_finds_the_3pm_meeting(dec_23):
    res = await dec_23("Is Abhishek free tomorrow at 3 PM?")
    titles = [s["title"] for s in res["sources_used"]]
    assert "Intro call" in titles
    assert "Evening class" not in titles
    assert "on Wednesday, December 23, 2026 from 03:00 PM to 03:30 PM" in res["evidence_summary"]
    assert "Intro call" in res["response_text"]


async def test_extra_words_do_not_hide_the_meeting(dec_23):
    res = await dec_23("Is he free for an interview tomorrow at 3 PM?")
    assert "Intro call" in [s["title"] for s in res["sources_used"]]


async def test_10pm_event_is_worded_in_local_time(dec_23):
    res = await dec_23("Is Abhishek free tomorrow at 10 PM?")
    assert [s["title"] for s in res["sources_used"] if s["id"] != "calendar_check"] == ["Evening class"]
    assert "10:00 PM" in res["evidence_summary"]


def test_windows_are_local_time_converted_to_utc():
    asked = datetime.datetime(2026, 12, 23, 9, 30, tzinfo=UTC)  # 3 PM IST
    for query in ("tomorrow at 3 PM", "tomorrow at 3", "tomorrow 15:00"):
        start, end = nodes.parse_time_window_from_query(query)
        assert (start, end) == (asked - datetime.timedelta(hours=1), asked + datetime.timedelta(hours=2))

    start, end = nodes.parse_time_window_from_query("is he busy tomorrow?")
    assert start == datetime.datetime(2026, 12, 22, 18, 30, tzinfo=UTC)
    assert end == datetime.datetime(2026, 12, 23, 18, 29, 59, tzinfo=UTC)


def test_tomorrow_uses_the_local_date_after_midnight(monkeypatch):
    # 1 AM on 23 Dec in India is still 22 Dec in UTC
    now = datetime.datetime(2026, 12, 22, 19, 30, tzinfo=UTC)
    monkeypatch.setattr(nodes, "_now_local", lambda: now.astimezone(nodes.OWNER_TZ))
    start, _ = nodes.parse_time_window_from_query("tomorrow")
    assert start == datetime.datetime(2026, 12, 23, 18, 30, tzinfo=UTC)  # 24 Dec 00:00 IST


def test_all_day_event_keeps_its_date():
    item = {"is_all_day": True, "start_time": "2026-12-23T00:00:00+00:00", "end_time": "2026-12-24T23:59:59+00:00"}
    assert nodes._format_event_when(item) == "all day on Wednesday, December 23, 2026"
