"""Works out which day and time a caller is asking about. All times are in the timezone of `now`."""
import calendar
import datetime
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

DAY = datetime.timedelta(days=1)


def _names(full: List[str], extra: Dict[str, int], start: int) -> Dict[str, int]:
    table = {name.lower(): i for i, name in enumerate(full, start) if name}
    table.update({name.lower()[:3]: i for i, name in enumerate(full, start) if name})
    return {**table, **extra}


MONTHS = _names(list(calendar.month_name)[1:], {"sept": 9}, 1)
WEEKDAYS = _names(list(calendar.day_name), {"tues": 1, "thur": 3, "thurs": 3}, 0)
DAY_PARTS = {"morning": (6, 12), "afternoon": (12, 17), "evening": (17, 21), "tonight": (19, 24), "night": (19, 24)}


def _alternatives(words) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


_MONTH = _alternatives(MONTHS)
_YEAR = r"(?:,?\s*(?P<year>\d{4})\b)?"
_CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"

DAY_MONTH = re.compile(rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?(?P<month>{_MONTH})\b{_YEAR}")
MONTH_DAY = re.compile(rf"\b(?P<month>{_MONTH})\s+(?:the\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b(?!:|\s*(?:am|pm)\b){_YEAR}")
ISO_DATE = re.compile(r"\b(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})\b")
NUMERIC_DATE = re.compile(r"\b(?P<day>\d{1,2})[/.-](?P<month>\d{1,2})[/.-](?P<year>\d{4})\b")
ORDINAL_DAY = re.compile(r"\b(?:on|at|by|for|about)\s+(?:the\s+)?(?P<day>\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:round|interview|meeting|call|time|floor))")
WEEKDAY = re.compile(
    rf"\b(?:(?P<rel>on|this|next|last|coming)\s+(?P<short>{_alternatives(WEEKDAYS)})"
    rf"|(?P<full>{_alternatives(n.lower() for n in calendar.day_name)}))\b"
)
WEEKDAY_THE = re.compile(rf"\b(?:{_alternatives(n.lower() for n in calendar.day_name)}),?\s+(?:the\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)\b")
IN_DAYS = re.compile(r"\bin\s+(\d{1,2}|one|two|three|four|five|six|seven)\s+days?\b")
RIGHT_NOW = re.compile(r"\b(?:right now|just now|now|at the moment|currently)\b")
RELATIVE = re.compile(r"\b(day after tomorrow|day before yesterday|day after yesterday|tomorrow|yesterday|today|tonight|(?:this |next |last |the )?weekend|(?:this|next) week|last night)\b")
RELATIVE_OFFSET = {"day after tomorrow": 2, "tomorrow": 1, "today": 0, "tonight": 0, "yesterday": -1, "last night": -1, "day before yesterday": -2,
                   "day after yesterday": -2}  # callers say this when they mean two days ago

TIME_RANGE = re.compile(rf"\b{_CLOCK}\s*(?:-|–|to|and|till|until)\s*{_CLOCK}\b")
TIME_POINTS = (
    re.compile(rf"\bat\s+{_CLOCK}\b"),
    re.compile(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b"),
    re.compile(r"\b(\d{1,2})()\s*(am|pm)\b"),
    re.compile(r"\b(\d{1,2})()()\s*o'?\s?clock\b"),
    re.compile(rf"\b{_CLOCK}\s+in\s+the\s+(?:morning|afternoon|evening)\b"),
)
PAST_TENSE = re.compile(r"\b(was|were|did|had)\b")
PRESENT_TENSE = re.compile(r"\b(is|are|will|can|does|do|has|next|this|coming)\b")


@dataclass
class AskedTime:
    start: datetime.datetime
    end: datetime.datetime
    kind: str  # "moment" (4 PM), "range" (3 to 5 PM, morning) or "days"

    @property
    def text(self) -> str:
        day = "%A, %B %d, %Y"
        if self.kind == "moment":
            return self.start.strftime(f"{day} at %I:%M %p")
        if self.kind == "range":
            return f"{self.start.strftime(f'{day} from %I:%M %p')} to {self.end.strftime('%I:%M %p')}"
        last = self.end - datetime.timedelta(seconds=1)
        if last.date() == self.start.date():
            return self.start.strftime(day)
        return f"{self.start.strftime(day)} to {last.strftime(day)}"


class UnclearDate(ValueError):
    """The caller named a date that does not exist, such as 31 February."""


HOURS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
SPOKEN_MINUTES = {"fifteen": 15, "thirty": 30, "forty five": 45, "forty-five": 45}
_SPOKEN = rf"({_alternatives(HOURS)})(?:\s+({_alternatives(SPOKEN_MINUTES)}))?"
# "nine pm", "at nine", "from three to five pm". A number word anywhere else, as in "one meeting", is not a time.
SPOKEN_TIMES = (
    re.compile(rf"\b(?P<before>){_SPOKEN}(?=\s*(?:am|pm|o'?\s?clock)\b)"),
    re.compile(rf"\b(?P<before>(?:at|by|around)\s+){_SPOKEN}(?=\s*(?:$|[?.,]|(?:to|till|until|today|tomorrow|tonight|yesterday|on|in the)\b))"),
    re.compile(rf"\b(?P<before>(?:from|between)\s+){_SPOKEN}(?=\s+(?:to|and|till|until)\s+\d)"),
)


HOLIDAYS = (
    (re.compile(r"\bnew year'?s'? eve\b"), "31 december"),
    (re.compile(r"\bnew year'?s'? day\b"), "1 january"),
    (re.compile(r"\bchristmas(?: day)?\b(?! eve| part| trip)"), "25 december"),
)


def _digits(m: re.Match) -> str:
    minutes = f":{SPOKEN_MINUTES[m[3]]}" if m[3] else ""
    return f"{m['before']}{HOURS[m[2]]}{minutes}"


def _normalize(query: str) -> str:
    q = query.lower().replace("’", "'")
    q = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", q)
    q = re.sub(r"\b(?:uh|um|hmm|er)\b[\s,.]*", "", q)
    for pattern in SPOKEN_TIMES:
        q = pattern.sub(_digits, q)
    for holiday, date in HOLIDAYS:
        q = holiday.sub(date, q)
    return re.sub(r"\b(?:12\s+)?noon\b", "12 pm", q)


def _make_date(day: int, month: int, year: Optional[int], today: datetime.date) -> datetime.date:
    """Without a year, pick the closest one: in December, "5 January" is next month."""
    found = []
    for y in ([year] if year else range(today.year - 1, today.year + 2)):
        try:
            found.append(datetime.date(y, month, day))
        except ValueError:
            continue
    if not found:
        raise UnclearDate(f"{day}/{month}")
    return min(found, key=lambda d: abs(d - today))


def _next_day_of_month(day: int, today: datetime.date) -> datetime.date:
    for ahead in range(62):
        date = today + ahead * DAY
        if date.day == day:
            return date
    raise UnclearDate(str(day))


def _weekday_date(m: re.Match, today: datetime.date, past: bool) -> datetime.date:
    ahead = (WEEKDAYS[m["short"] or m["full"]] - today.weekday()) % 7
    if m["rel"] == "last" or (past and ahead > 0):
        ahead -= 7
    elif m["rel"] == "next" and ahead == 0:
        ahead = 7
    return today + ahead * DAY


def _find_days(q: str, today: datetime.date, past: bool = False) -> Tuple[Optional[Tuple[datetime.date, datetime.date]], str]:
    """Returns the (first, last) day asked about, and the query without the date words."""
    for pattern in (ISO_DATE, NUMERIC_DATE, DAY_MONTH, MONTH_DAY):
        if m := pattern.search(q):
            month = MONTHS.get(m["month"]) or int(m["month"])
            date = _make_date(int(m["day"]), month, int(m["year"]) if m["year"] else today.year + 1 if "next year" in q else None, today)
            return (date, date), q[:m.start()] + " " + q[m.end():]

    if m := WEEKDAY_THE.search(q):  # "Monday the 4th" is not simply the coming Monday
        date = _next_day_of_month(int(m["day"]), today)
        return (date, date), q[:m.start()] + " " + q[m.end():]

    if m := RELATIVE.search(q):
        word = m[1]
        if word.endswith("weekend"):
            weeks = {"next": 7, "last": -7}.get(word.split()[0], 0)  # on a Monday, "next weekend" is not the coming one
            saturday = today + (5 - today.weekday() + weeks) * DAY
            days = (saturday, saturday + DAY)
        elif word.endswith("week"):
            monday = today - today.weekday() * DAY
            days = (today, monday + 6 * DAY) if word.startswith("this") else (monday + 7 * DAY, monday + 13 * DAY)
        else:
            date = today + RELATIVE_OFFSET[word] * DAY
            named = WEEKDAY.search(q)
            if named and named["full"] and date.weekday() != WEEKDAYS[named["full"]]:
                # "Yesterday, Saturday" on a Monday: the named day is the surer one
                date = _weekday_date(named, today, past or RELATIVE_OFFSET[word] < 0)
            days = (date, date)
        rest = q if word in ("tonight", "last night") else q[:m.start()] + " " + q[m.end():]
        return days, rest

    if m := IN_DAYS.search(q):
        date = today + (HOURS.get(m[1]) or int(m[1])) * DAY
    elif m := ORDINAL_DAY.search(q):
        date = _next_day_of_month(int(m["day"]), today)
    elif m := WEEKDAY.search(q):
        date = _weekday_date(m, today, past)
    else:
        return None, q
    return (date, date), q[:m.start()] + " " + q[m.end():]


def _minutes(hour: str, minute: Optional[str], meridiem: Optional[str], day_part: Optional[str]) -> Optional[int]:
    h, mins = int(hour), int(minute or 0)
    if meridiem and not 1 <= h <= 12:
        return None
    if not meridiem and 1 <= h <= 12:
        if day_part:
            meridiem = "am" if day_part == "morning" else "pm"
        elif h <= 7:
            meridiem = "pm"  # "at 3" on a call means 3 PM, not 3 AM
    if meridiem:
        h = h % 12 + (12 if meridiem == "pm" else 0)
    return h * 60 + mins if h <= 23 and mins <= 59 else None


def _find_time(q: str) -> Tuple[Optional[int], Optional[int]]:
    """Returns (start, end) in minutes after midnight. End is None for a single moment."""
    part = next((p for p in DAY_PARTS if re.search(rf"\b{p}\b", q)), None)

    if m := TIME_RANGE.search(q):
        h1, m1, mer1, h2, m2, mer2 = m.groups()
        if mer1 or mer2 or part or re.search(r"\b(between|from)\s+$", q[:m.start()]):
            end = _minutes(h2, m2, mer2, part)
            start = _minutes(h1, m1, mer1 or mer2, part)
            if start is not None and end is not None and start >= end and not mer1:
                start = _minutes(h1, m1, "am", part)  # "11 to 1 pm"
            if start is not None and end is not None and start < end:
                return start, end

    for pattern in TIME_POINTS:
        if m := pattern.search(q):
            start = _minutes(m[1], m[2], m[3], part)
            if start is not None:
                return start, None

    if part:
        return DAY_PARTS[part][0] * 60, DAY_PARTS[part][1] * 60
    return None, None


def find_asked_time(query: str, now: datetime.datetime, earlier_queries: Optional[List[str]] = None) -> Optional[AskedTime]:
    """None when the caller named no day or time. `earlier_queries` (oldest first) lets "and at 5?" keep the day."""
    today = now.date()
    q = _normalize(query)
    past = bool(PAST_TENSE.search(q))
    if not past and not PRESENT_TENSE.search(q) and earlier_queries:
        past = bool(PAST_TENSE.search(_normalize(earlier_queries[-1])))  # "Was he free yesterday?" ... "Saturday 4 PM"
    days, rest = _find_days(q, today, past)
    start_min, end_min = _find_time(rest)
    if days is None and start_min is None:
        if RIGHT_NOW.search(q) and re.search(r"\b(?:free|busy|available|talk|speak|call|doing)\b", q):
            return AskedTime(now, now + datetime.timedelta(minutes=1), "moment")
        return None

    def at(date: datetime.date, minutes: int = 0) -> datetime.datetime:
        midnight = datetime.datetime.combine(date + (minutes // 1440) * DAY, datetime.time(), tzinfo=now.tzinfo)
        return midnight.replace(hour=minutes % 1440 // 60, minute=minutes % 60)

    if days is None:
        for earlier in reversed(earlier_queries or []):
            try:
                days, _ = _find_days(_normalize(earlier), today)
            except UnclearDate:
                continue
            if days:
                break
        else:
            # "Is he free at 9 AM?" asked in the evening means tomorrow
            passed = at(today, end_min or start_min) < now and not past
            days = (today + DAY, today + DAY) if passed else (today, today)

    if start_min is None or days[0] != days[1]:
        return AskedTime(at(days[0]), at(days[1] + DAY), "days")
    if end_min is None:
        start = at(days[0], start_min)
        return AskedTime(start, start + datetime.timedelta(minutes=1), "moment")
    return AskedTime(at(days[0], start_min), at(days[0], end_min), "range")
