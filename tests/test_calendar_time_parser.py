import datetime

from app.agent import nodes
from app.agent.nodes import OWNER_TZ


def parse_time_window_from_query(query):
    """Windows come back in UTC; view them in the owner's timezone, which is what callers mean."""
    start, end = nodes.parse_time_window_from_query(query)
    return start.astimezone(OWNER_TZ), end.astimezone(OWNER_TZ)


def test_bare_numbers_are_not_treated_as_clock_hours():
    start, end = parse_time_window_from_query("Is Abhishek free for round 2 interview?")
    # Should fall back to 90-day forward window, not 02:00 UTC today
    assert (end - start).days >= 89


def test_duration_with_tomorrow_uses_full_day_window():
    start, end = parse_time_window_from_query("Does he have a 15 minute sync tomorrow?")
    tomorrow = datetime.datetime.now(OWNER_TZ).date() + datetime.timedelta(days=1)
    assert start.date() == tomorrow
    assert (start.hour, start.minute) == (0, 0)
    assert (end.hour, end.minute) == (23, 59)


def test_explicit_time_formats_still_work():
    tomorrow = datetime.datetime.now(OWNER_TZ).date() + datetime.timedelta(days=1)

    s1, e1 = parse_time_window_from_query("Is he free tomorrow at 4 pm?")
    assert (s1.date(), s1.hour, e1.hour) == (tomorrow, 15, 18)

    s2, e2 = parse_time_window_from_query("Meeting tomorrow 16:30")
    assert (s2.date(), s2.hour, s2.minute, e2.hour, e2.minute) == (tomorrow, 15, 30, 18, 30)

    s3, e3 = parse_time_window_from_query("Call at 12 am tomorrow")
    assert (s3.date(), e3.hour) == (tomorrow - datetime.timedelta(days=1), 2)


def test_invalid_time_does_not_crash():
    start, end = parse_time_window_from_query("Is he busy at 25:99?")
    assert (end - start).days >= 89

    start2, end2 = parse_time_window_from_query("Meeting at 13 pm")
    assert (end2 - start2).days >= 89
