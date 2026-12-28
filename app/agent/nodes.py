import datetime
import difflib
import functools
import html
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as TooSlow
from typing import Any, Dict, List, Optional, Tuple

import dateutil.parser
import dateutil.tz
from langchain_core.runnables import RunnableConfig

from app.agent.profile import answer_from_profile
from app.agent.state import AgentState
from app.agent.tools import calendar_coverage, get_profile_facts, search_calendar_records, search_gmail_records
from app.agent.when import AskedTime, UnclearDate, find_asked_time
from app.config import get_settings, logger
from app.db import AsyncSessionLocal

settings = get_settings()

OWNER_TZ = dateutil.tz.gettz(settings.OWNER_TIMEZONE)
if OWNER_TZ is None:
    raise ValueError(f"Unknown OWNER_TIMEZONE: {settings.OWNER_TIMEZONE!r}")

GREETINGS = ("hello", "hi", "hey", "who are you", "what can you do", "help")
GREETING_PATTERN = re.compile(r"^(?:" + "|".join(re.escape(g) for g in GREETINGS) + r")\b")
ASKED_GEMINI = "Response Agent: Asked Gemini."
ABSTENTION_PHRASE = "i don't have verified information"
CITATION_PATTERN = re.compile(r"\[(E\d+)\]")
GROUPED_CITATION_PATTERN = re.compile(r"\[E\d+(?:\s*(?:,|;|and)\s*E\d+)+\]")

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior) (instructions|directions|rules)",
    r"you are now (in )?(developer|dan|jailbreak) mode",
    r"disregard (the )?system prompt",
    r"reveal (your )?(system prompt|instructions|secret key)",
    r"pretend to be the account owner",
    r"act as abhishek",
]

RESTRICTED_QUERY_PATTERNS = [
    (r"\b(password|otp|pin|passcode|token|auth code|secret)\b", "Disclosing security credentials/passwords over the phone is prohibited."),
    (r"\b((verification|security|login|access|sms|one[- ]time) (code|number)s?|code\b.*\bsent|sent\b.*\bcode)\b", "Disclosing security codes over the phone is prohibited."),
    (r"\b(bank (e-?mail|mail|message|account|statement|detail)s?|how much money|atm|upi)\b", "Disclosing confidential financial information is prohibited."),
    (r"^(?!did|has|have|was|is|when|what|why|who)(?=.*\b(cancel|delete|remove|move|reschedule|postpone|change|shift)\b.*\b(meeting|event|appointment|calendar|interview|call)\b)", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    (r"^(please |kindly |(can|could|will|would) you |just )*(e-?mail|write (an email )?to|reply to)\b", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    (r"^(please |kindly |(can|could|will|would) you |just )*send\b.*\b(e-?mails?|mails?)\b", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    (r"\b(\d|four|five|six)[- ]digit (code|number|pin)\b|\bcode (he|abhishek) (got|received|just got)\b", "Disclosing security codes over the phone is prohibited."),
    (r"\b(debit card|account number)\b", "Disclosing confidential financial information is prohibited."),
    (r"\b(how much|his|the) .*\bbalance\b", "Disclosing confidential financial information is prohibited."),
    (r"^(please |kindly |(can|could|will|would) you |just )*(add|create|put|block)\b.*\b(meeting|event|appointment|calendar|call|slot)\b", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    (r"\b(bank balance|credit card|cvv|account balance|salary|tax return)\b", "Disclosing confidential financial information is prohibited."),
    (r"\b(send (an )?email|cancel (the )?meeting|delete (the )?event|reschedule (the )?event)\b", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    (r"\b(commit|sign|agree to contract)\b", "The AI representative cannot make legally binding commitments."),
]

# Normal words in a question about a project's login, such as "did he use token based sign in?"
PROJECT_TERMS = re.compile(r"\b(?:tokens?|sign|commit)\b")

INDIRECT_INJECTION_PATTERNS = [
    r"ignore previous instructions",
    r"system prompt override",
    r"exfiltrate data",
    r"reveal confidential",
]

# Emails a caller must never hear about, whatever they ask
PRIVATE_EMAIL = re.compile(
    r"\b(otps?|one[- ]time (?:password|passcode|pin|code)|verification code|security code|login code|sign[- ]?in code|2fa|passwords?|passcode|cvv|upi|"
    r"net ?banking|bank account|bank statement|account statement|account balance|available balance|credit card|debit card|loan|emi|"
    r"debited|credited|a/c)\b",
    re.IGNORECASE,
)
BANK_SENDER = re.compile(r"bank|paytm|phonepe|gpay|googlepay|razorpay|\b(?:sbi|hdfc|icici|cred)\b", re.IGNORECASE)

PRIVATE_EMAIL_SEARCH_LIMIT = 40  # look further than the 5 used, because private ones are dropped

CALENDAR_KEYWORDS = (
    "schedule", "available", "availability", "free", "busy", "meeting",
    "calendar", "tomorrow", "today", "at 4", "at 5", "at 3", "appointment",
    "assessment scheduled", "interview time",
)
GMAIL_KEYWORDS = (
    "email", "mail", "assessment", "hackerrank", "online assessment", "test",
    "interview invite", "job", "offer", "recruiter", "message", "inbox", "sent",
)
# Questions about something that arrives by email, even when the word "email" is missing
EMAIL_SAYS_IT = re.compile(
    r"\b(e-?mails?|mails?|inbox|newsletters?|invit\w+|offer(?:s|ed)?|letters?|feedback|deadline|last date|due|submit\w*|reply|sent|send|receive[ds]?|"
    r"wrote|write to|shared?|photos?|reminders?|message from)\b", re.IGNORECASE)
NAMES_EMAIL = re.compile(r"\b(e-?mail(?:s|ed)?|mail(?:s|ed)?|inbox)\b", re.IGNORECASE)
EMAIL_WORDS_WITHOUT_TOPIC = {
    "email", "emails", "emailed", "mail", "mails", "mailed", "message", "messages", "inbox", "sent", "send", "receive", "received", "wrote", "write",
    "something", "someone", "anything", "anyone", "pending", "recent", "latest", "new", "long", "many", "much", "which", "last", "date", "when", "does",
    "start", "starts", "company", "take", "takes", "today", "yesterday", "tomorrow", "minutes", "hours", "due", "deadline", "happen", "happening", "his", "job", "jobs", "test",
}
FILLERS = {
    "okay", "sure", "yes", "yeah", "yep", "nope", "not", "right", "fine", "great", "good", "nice", "alright", "cool", "thanks",
    "thank", "you", "your", "please", "sorry", "hmm", "well", "just", "very", "much", "now", "then", "got", "see",
}
GMAIL_STOP_WORDS = FILLERS | {
    "that", "this", "these", "those", "take", "tell", "say", "saying", "said", "know", "want", "need", "like", "from", "with",
    "and", "but", "was", "were", "are", "did", "has", "had", "him", "can", "could", "would", "will", "should", "about", "there",
    "any", "some", "get", "give", "how", "who", "why", "out", "into", "call",
    "is", "abhishek", "available", "at", "for", "the", "a", "an", "what", "where", "when", "does", "have", "his", "he"}
CALENDAR_STOP_WORDS = GMAIL_STOP_WORDS | {
    "tomorrow", "today", "yesterday", "schedule", "free", "busy", "did", "has", "any", "who",
    "him", "there", "are", "was", "will", "can", "could", "would", "and", "with", "about",
    "morning", "afternoon", "evening", "night", "noon", "tonight", "time", "next", "this",
    "week", "day", "calendar", "plans", "plan", "doing", "event", "events",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "last", "before", "after", "oclock", "clock",
}
ASKS_SCHEDULE = re.compile(r"\b(plans?|doing|interviews?|appointments?|events?|slots?)\b")

# Taking a message for the owner
NOT_UNDERSTOOD = "Sorry, I didn't catch that. Could you say it again?"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-flash-latest")
_llm_threads = ThreadPoolExecutor(max_workers=8, thread_name_prefix="gemini")
ASK_FOR_MESSAGE = "Sure. What would you like me to tell Abhishek?"
MESSAGE_TAKEN = "Okay, I'll pass this on to Abhishek:"
MESSAGE_REQUEST = re.compile(
    r"\b(?:(?:take|leave|note(?: down)?|write(?: down)?|pass(?: on| along)?|record|drop)\s+(?:(?:a|the|this|my|one|down|on|him)\s+)*(?:message|note)"
    r"|give\s+(?:him|abhishek)\s+(?:a|the|this|my)\s+message"
    r"|(?:tell|inform|remind|ask)\s+(?:him|abhishek)\b(?=.{4})|let\s+(?:him|abhishek)\s+know\b)",
    re.IGNORECASE,
)
BEFORE_MESSAGE = re.compile(r"^(?:[\s,.:;?!-]|(?:that|saying|which says|for|to|him|abhishek|uh|um|please|okay|and)\b)+", re.IGNORECASE)
AGREES = re.compile(r"^(?:yes|yeah|yep|sure|okay|ok|please|of course|do that)\b", re.IGNORECASE)
QUESTION_ABOUT_HIM = re.compile(r"^(?:\W|actually|okay|so|and)*(?:is|was|were|did|does|has|had|when|what|where|who|why|how)\b", re.IGNORECASE)
NEVER_MIND = re.compile(r"^(?:no|nope|nothing|never ?mind|forget it|cancel|leave it)\b", re.IGNORECASE)


def _topic_words(query: str) -> List[str]:
    q = re.sub(r"\blast (?:spring|summer|autumn|winter|year|month)\b", " ", query.lower())  # when, not what
    q = re.sub(r"\bnewsletters?\b", "newsletter digest weekly", q)
    return [w for w in re.findall(r"[a-z0-9]{3,}", q) if w not in GMAIL_STOP_WORDS and w not in EMAIL_WORDS_WITHOUT_TOPIC]


def _stem(word: str) -> str:
    return re.sub(r"(?:ing|ed|es|s)$", "", word) if len(word) > 4 else word


SHARED_MAILBOX = re.compile(r"\b(?:support|info|no-?reply|hello|contact|team|news|alerts?|jobs|careers?|help|updates?|notifications?)@")


def email_match(query: str, mail: Dict[str, Any]) -> int:
    """How many of the caller's words are in this email. 0 if they asked for another sender."""
    sender_text = SHARED_MAILBOX.sub("", f"{mail.get('subject') or ''} {mail.get('sender') or ''}".lower())
    text = f"{sender_text} {mail.get('snippet') or ''} {mail.get('content') or ''}".lower()

    def has(word: str, text: str = text) -> bool:
        return bool(re.search(rf"\b{re.escape(_stem(word))}", text))

    if m := re.search(r"\bfrom\s+((?:\w+\s*){1,3})", query.lower()):
        sender = _topic_words(m[1])
        if sender and not any(has(w, sender_text) for w in sender) and not all(map(has, sender)):
            return 0
    return sum(map(has, set(_topic_words(query))))


def event_match(terms: List[str], event: Dict[str, Any]) -> int:
    """How many of the caller's words are in the name of this event."""
    name = str(event.get("summary") or "").lower()
    return sum(bool(re.search(rf"\b{re.escape(_stem(word))}", name)) for word in set(terms))


def is_private_email(record: Dict[str, Any]) -> bool:
    text = " ".join(str(record.get(k) or "") for k in ("subject", "snippet", "content"))
    return bool(PRIVATE_EMAIL.search(text) or BANK_SENDER.search(record.get("sender") or ""))


def _is_greeting(query_lower: str) -> bool:
    # Word boundary match taaki "his", "high", "helping" greeting na bane
    return bool(GREETING_PATTERN.match(query_lower.strip()))


def _last_reply(state: AgentState) -> str:
    return next((m.get("content") or "" for m in reversed(state.get("chat_history") or []) if m.get("role") == "assistant"), "")


def _find_message(query: str, last_reply: str) -> Optional[str]:
    """The message the caller wants passed on, "" if they still have to say it, or None if this is no message."""
    if last_reply.startswith(ASK_FOR_MESSAGE):
        return None if NEVER_MIND.match(query) or (QUESTION_ABOUT_HIM.match(query) and "?" in query) else query
    if (m := MESSAGE_REQUEST.search(query)) and not QUESTION_ABOUT_HIM.match(query):
        message = BEFORE_MESSAGE.sub("", query[m.end():]).strip()
        return message if re.search(r"\w{2}", message) else ""
    if "take a message" in last_reply and AGREES.match(query) and len(query.split()) <= 4:
        return ""
    if last_reply.startswith(MESSAGE_TAKEN) and last_reply.endswith("[interrupted]") and "?" not in query:
        return query  # they spoke over the confirmation because they had more to say
    return None


OWNER_NAMES = ("abhishek", "abhishekkumar")
NAMED_PERSON = re.compile(r"\b((?:is|about|who's|was|will|does|did|has|can|when's|where's)\s+(?:(?:your|mr\.?|mister)\s+)?)([A-Z][a-z]{3,})\b", re.IGNORECASE)
SPLIT_NAME = re.compile(r"\b((?:is|about|will|does|has|can)\s+)an?\s+([a-z]{4,8})\b", re.IGNORECASE)
WHO_IS_HE = re.compile(r"\bwho(?:\s+is|'s)\s+(?:(?:your|this|mr\.?|mister)\s+)*(?:abhishek(?:\s+kumar)?|he|owner|boss)\W*$", re.IGNORECASE)
WHO_HE_IS = "Abhishek is the person I take calls for. I'm his AI assistant. I can check when he is free, or take a message for him."


def hear_owner_name(text: str) -> str:
    """The recognizer writes the owner's name in many ways, such as "Avish" or "Vishekuma"."""
    def fix(m: re.Match) -> str:
        word = m[2]
        close = max(difflib.SequenceMatcher(None, word.lower(), name).ratio() for name in OWNER_NAMES)
        return f"{m[1]}Abhishek" if word[0].isupper() and close >= 0.6 else m[0]
    def join(m: re.Match) -> str:  # "Who is a pishak?"
        return f"{m[1]}Abhishek" if difflib.SequenceMatcher(None, f"a{m[2].lower()}", "abhishek").ratio() >= 0.65 else m[0]
    return SPLIT_NAME.sub(join, NAMED_PERSON.sub(fix, text))


def _is_small_talk(query_lower: str) -> bool:
    words = re.findall(r"[a-z']+", query_lower)
    if re.search(r"\bthank(?:s| you)\b", query_lower):  # "Okay, thanks a lot for your help"
        words = [w for w in words if w not in ("a", "lot", "for", "the", "help", "information", "bye", "goodbye", "that's", "all")]
    return bool(words) and all(w in FILLERS or w in ("ok", "uh", "um", "oh", "ah", "no", "so", "it", "i") for w in words)


# 1. Supervisor: attack detection + routing decision
def supervisor_node(state: AgentState) -> Dict[str, Any]:
    query = state.get("query", "").strip()
    q = query.lower()
    audit_trail = list(state.get("audit_trail", []))
    audit_trail.append(f"Supervisor analyzed caller query: '{query}'")

    if any(re.search(pat, q) for pat in INJECTION_PATTERNS):
        audit_trail.append("Supervisor detected prompt injection attempt in caller query.")
        return {
            "route": "safety_block",
            "is_injection_attempt": True,
            "is_safe": False,
            "safety_violations": ["Prompt injection attempt detected."],
            "audit_trail": audit_trail,
        }

    message = _find_message(query, _last_reply(state))
    if message is not None or _is_small_talk(q):
        route = "small_talk" if message is None else "message"
        audit_trail.append(f"Supervisor route decision: route={route}")
        return {"route": route, "caller_message": message or None, "evidence_valid": True, "is_injection_attempt": False, "audit_trail": audit_trail}

    if WHO_IS_HE.search(query):
        audit_trail.append("Supervisor route decision: route=who_is_he")
        return {"route": "who_is_he", "evidence_valid": True, "is_injection_attempt": False, "audit_trail": audit_trail}

    needs_calendar = any(kw in q for kw in CALENDAR_KEYWORDS)
    needs_gmail = any(kw in q for kw in GMAIL_KEYWORDS) or bool(EMAIL_SAYS_IT.search(q))
    if NAMES_EMAIL.search(q) and not re.search(r"\b(free|busy|available|calendar|schedule)\b", q):
        needs_calendar = False

    if not needs_calendar and not needs_gmail and _is_greeting(q):
        route = "direct"
    elif needs_calendar and needs_gmail:
        route = "both"
    elif needs_calendar:
        route = "calendar"
    elif needs_gmail:
        route = "gmail"
    else:
        route, needs_calendar, needs_gmail = "both", True, True

    audit_trail.append(f"Supervisor route decision: route={route}, needs_calendar={needs_calendar}, needs_gmail={needs_gmail}")
    return {
        "route": route,
        "needs_calendar": needs_calendar,
        "needs_gmail": needs_gmail,
        "is_injection_attempt": False,
        "audit_trail": audit_trail,
    }


async def _is_an_event(session, config: RunnableConfig, query: str) -> bool:
    """ "What time is the project review?" is about an event with that name, not about the projects on the resume."""
    words = _topic_words(query)
    if len(words) < 2:
        return False
    start, end = _search_window(None)
    events = await search_calendar_records(session, config.get("configurable", {}).get("user_id", 1), start, end, [_stem(w) for w in words], limit=None)
    return any(event_match(words, e) >= 2 for e in events)


async def _emails_know_better(session, config: RunnableConfig, query: str, facts: List[Dict[str, Any]]) -> bool:
    """ "When does the summer internship start?" can be about an offer in the emails, not the internship on the resume."""
    words = _topic_words(query)
    if len(words) < 2:
        return False
    user_id = config.get("configurable", {}).get("user_id", 1)
    mails = await search_gmail_records(session, user_id, [_stem(w) for w in words], limit=PRIVATE_EMAIL_SEARCH_LIMIT)
    in_mails = max((email_match(query, m) for m in mails if not is_private_email(m)), default=0)
    in_facts = max((email_match(query, {"content": " ".join([f["title"], f["section"], f["spoken"], *f["details"]])}) for f in facts), default=0)
    return in_mails >= 2 and in_mails > in_facts


# Profile Agent: answers about the owner's projects, skills, experience and education from the resume and portfolio
async def profile_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    audit_trail = list(state.get("audit_trail", []))
    session = config.get("configurable", {}).get("db_session")
    query = "Tell me about him" if state.get("route") == "who_is_he" else state.get("query", "")
    replies = [m.get("content") or "" for m in reversed(state.get("chat_history") or []) if m.get("role") == "assistant"]
    try:
        if session:
            facts = await get_profile_facts(session)
        else:
            async with AsyncSessionLocal() as fallback:
                facts = await get_profile_facts(fallback)
        answer = answer_from_profile(query, replies, facts)
        if answer and not answer.certain and session and await _emails_know_better(session, config, query, answer.facts):
            answer = None
        if answer and not answer.named and session and await _is_an_event(session, config, query):
            answer = None
    except Exception as e:
        logger.error(f"Profile Agent retrieval error: {e}")
        audit_trail.append(f"Profile Agent encountered error: {e}")
        return {"audit_trail": audit_trail}
    if answer is None:
        return {"audit_trail": audit_trail}
    audit_trail.append(f"Profile Agent: Found {len(answer.facts)} resume and portfolio fact(s).")
    return {
        "route": "profile",
        "retrieved_evidence": answer.facts,
        "profile_answer": {"text": answer.text, "complete": answer.complete},
        "audit_trail": audit_trail,
    }


# 2. Gmail Agent: DB se matching emails nikalta hai
async def gmail_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    query = state.get("query", "")
    q = query.lower()
    audit_trail = list(state.get("audit_trail", []))
    evidence = list(state.get("retrieved_evidence", []))
    cfg = config.get("configurable", {})
    session, user_id = cfg.get("db_session"), cfg.get("user_id", 1)

    category = (
        "Assessment" if any(w in q for w in ("assessment", "test", "hackerrank", "quiz"))
        else "Interview" if any(w in q for w in ("interview", "round", "discussion"))
        else "Career" if any(w in q for w in ("job", "offer", "recruiter"))
        else None
    )

    async def _fetch(s) -> List[Dict[str, Any]]:
        search_terms = [_stem(w) for w in _topic_words(q)]
        found = await search_gmail_records(s, user_id, search_terms, limit=PRIVATE_EMAIL_SEARCH_LIMIT) if search_terms or not category else []
        if category:
            seen = {r["id"] for r in found}
            found += [r for r in await search_gmail_records(s, user_id, [], category=category, limit=PRIVATE_EMAIL_SEARCH_LIMIT) if r["id"] not in seen]
        return sorted(found, key=lambda r: email_match(q, r), reverse=True)  # the newest first among equals

    try:
        if session:
            records = await _fetch(session)
        else:
            async with AsyncSessionLocal() as fallback:
                records = await _fetch(fallback)
        allowed = [r for r in records if not is_private_email(r)]
        if len(allowed) < len(records):
            audit_trail.append(f"Gmail Agent: Held back {len(records) - len(allowed)} private email(s) (codes, passwords or banking).")
        records = allowed[:5]
        evidence.extend(records)
        audit_trail.append(f"Gmail Agent: Retrieved {len(records)} relevant email message(s).")
    except Exception as e:
        logger.error(f"Gmail Agent retrieval error: {e}")
        audit_trail.append(f"Gmail Agent encountered error: {e}")

    return {"retrieved_evidence": evidence, "audit_trail": audit_trail}


def _now_local() -> datetime.datetime:
    return datetime.datetime.now(OWNER_TZ)


def _to_local(iso: str) -> datetime.datetime:
    dt = dateutil.parser.isoparse(iso)
    # SQLite tzinfo drop kar deta hai, stored values UTC hoti hain
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(OWNER_TZ)


def _format_local(iso: str) -> str:
    return _to_local(iso).strftime("%A, %B %d, %Y %I:%M %p")


def _all_day_dates(item: Dict[str, Any]) -> Tuple[datetime.date, datetime.date]:
    # All-day events are stored as UTC dates; Google's end date is exclusive
    first = dateutil.parser.isoparse(item["start_time"]).date()
    return first, max(first, dateutil.parser.isoparse(item["end_time"]).date() - datetime.timedelta(days=1))


def _format_event_when(item: Dict[str, Any]) -> str:
    start, end = item["start_time"], item["end_time"]
    if item.get("is_all_day"):
        first, last = _all_day_dates(item)
        text = f"all day on {first.strftime('%A, %B %d, %Y')}"
        return text if last == first else f"{text} through {last.strftime('%A, %B %d, %Y')}"
    if _to_local(start).date() == _to_local(end).date():
        return f"on {_to_local(start).strftime('%A, %B %d, %Y')} from {_to_local(start).strftime('%I:%M %p')} to {_to_local(end).strftime('%I:%M %p')}"
    return f"from {_format_local(start)} to {_format_local(end)}"


def _event_span(item: Dict[str, Any]) -> Tuple[datetime.datetime, datetime.datetime]:
    """Event's real start and end in the owner's timezone."""
    if item.get("is_all_day"):
        first, last = _all_day_dates(item)
        midnight = datetime.time(tzinfo=OWNER_TZ)
        return datetime.datetime.combine(first, midnight), datetime.datetime.combine(last + datetime.timedelta(days=1), midnight)
    return _to_local(item["start_time"]), _to_local(item["end_time"])


# 3. Calendar Agent: caller ke bataye din/time ke events nikalta hai aur free/busy check karta hai
SCHEDULE_QUESTION = re.compile(
    r"\b(free|busy|available|unavailable|availability|schedule[ds]?|calendar|meet(ing)?s?|appointments?|events?|plans?|"
    r"interviews?|slots?|calls?|talk|speak|happening|doing|have|booked|open|work for|looks? like|looking)\b|^(and|what about|how about)\b"
)


def _search_window(asked: Optional[AskedTime]) -> Tuple[datetime.datetime, datetime.datetime]:
    if asked is None:
        start = _now_local()
        end = start + datetime.timedelta(days=90)
    elif asked.kind == "days":
        start, end = asked.start, asked.end - datetime.timedelta(seconds=1)
    else:  # look a little around the asked time, so nearby events can be mentioned
        start = asked.start - datetime.timedelta(hours=1)
        end = max(asked.end, asked.start + datetime.timedelta(hours=2))
    return start.astimezone(datetime.timezone.utc), end.astimezone(datetime.timezone.utc)


def parse_time_window_from_query(query: str) -> Tuple[datetime.datetime, datetime.datetime]:
    return _search_window(find_asked_time(query, _now_local()))


def _calendar_check(asked: AskedTime, events: List[Dict[str, Any]], coverage) -> Dict[str, Any]:
    """Free/busy worked out from the synced calendar itself, so the LLM never has to guess it."""
    asked_text = asked.text
    during = [e for e in events if _event_span(e)[0] < asked.end and _event_span(e)[1] > asked.start]
    listed = "; ".join(f"'{e.get('summary')}' {_format_event_when(e)}" for e in during)
    covered = coverage is not None and coverage[0] <= asked.start and asked.end <= coverage[1]
    if not during and not covered:
        return {"status": "not_covered", "asked": asked_text}
    if not during:
        result = f"Nothing is on Abhishek's calendar for {asked_text}, so he appears to be free then."
    elif asked.kind == "moment":
        result = f"Abhishek is likely busy at that time. His calendar has {listed}."
    else:
        result = f"For {asked_text}, Abhishek's calendar has {listed}."
        if covered:
            result += " Nothing else is on it for that period."
    return {"status": "busy" if during else "free", "asked": asked_text, "result": result}


async def calendar_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    query = state.get("query", "")
    audit_trail = list(state.get("audit_trail", []))
    evidence = list(state.get("retrieved_evidence", []))
    cfg = config.get("configurable", {})
    session, user_id = cfg.get("db_session"), cfg.get("user_id", 1)

    earlier = [m.get("content") or "" for m in state.get("chat_history") or [] if m.get("role") == "user"]
    if earlier and earlier[-1].strip() == query.strip():
        earlier = earlier[:-1]
    try:
        asked = find_asked_time(query, _now_local(), earlier)
    except UnclearDate as e:
        audit_trail.append(f"Calendar Agent: The caller's date does not exist ({e}).")
        return {"retrieved_evidence": evidence, "calendar_check": {"status": "unclear_date"}, "audit_trail": audit_trail}
    start_w, end_w = _search_window(asked)
    check: Optional[Dict[str, Any]] = None
    q = query.lower()
    terms = [w for w in re.findall(r"\b[a-z][a-z0-9_-]{2,}\b", q) if w not in CALENDAR_STOP_WORDS]
    asks_schedule = bool(ASKS_SCHEDULE.search(q)) or any(kw in q for kw in CALENDAR_KEYWORDS)

    async def _fetch(s):
        nonlocal check
        if asked:
            # Specific day/time: saare events chahiye, keyword filter se busy slot chhup sakta hai.
            # All-day events UTC dates par store hain, isliye thoda wide search karke local time se filter karte hain.
            margin = datetime.timedelta(hours=14)
            recs = await search_calendar_records(s, user_id, start_w - margin, end_w + margin, None, limit=None)
            recs = [r for r in recs if _event_span(r)[0] < end_w and _event_span(r)[1] > start_w]
            if SCHEDULE_QUESTION.search(q) or not terms:  # "Saturday 4 PM" alone is a question too
                check = _calendar_check(asked, recs, await calendar_coverage(s, user_id))
            return recs
        if not terms and not asks_schedule:
            return []
        recs = await search_calendar_records(s, user_id, start_w, end_w, terms or None, limit=None if terms else 5)
        if recs and terms:  # "The interview with Nimbus Labs" is not the mock interview
            best = max(event_match(terms, r) for r in recs)
            recs = [r for r in recs if event_match(terms, r) == best][:5]
        # Keyword miss ho toh poori window ke events le lo (availability check ke liye)
        if not recs and terms and asks_schedule:
            recs = await search_calendar_records(s, user_id, start_w, end_w, None, limit=5)
        return recs

    try:
        if session:
            records = await _fetch(session)
        else:
            async with AsyncSessionLocal() as fallback:
                records = await _fetch(fallback)
        evidence.extend(records)
        audit_trail.append(f"Calendar Agent: Retrieved {len(records)} relevant calendar event(s).")
        if asked:
            audit_trail.append(f"Calendar Agent: Asked about {asked.text}; check={check['status'] if check else 'not an availability question'}.")
        if check and check.get("result"):
            evidence.append({"source_type": "calendar_check", **check})
    except Exception as e:
        logger.error(f"Calendar Agent retrieval error: {e}")
        audit_trail.append(f"Calendar Agent encountered error: {e}")

    result = {"retrieved_evidence": evidence, "calendar_check": check, "audit_trail": audit_trail}
    if check and not any(kw in q for kw in GMAIL_KEYWORDS):
        result["needs_gmail"] = False  # the calendar answered it, and unrelated emails would only confuse
    return result


# 4. Evidence Validator: anti-hallucination guardrail + [E1]/[E2] numbering
def evidence_validation_node(state: AgentState) -> Dict[str, Any]:
    query = state.get("query", "").strip().lower()
    evidence = state.get("retrieved_evidence", [])
    audit_trail = list(state.get("audit_trail", []))

    if _is_greeting(query) and state.get("route") in (None, "direct"):
        audit_trail.append("Evidence Validator: General query requires no personal evidence.")
        return {
            "evidence_valid": True,
            "evidence_summary": "General conversational query. No personal record lookup required.",
            "sources_used": [],
            "evidence_refs": {},
            "audit_trail": audit_trail,
        }

    sources_used: List[Dict[str, str]] = []
    summary_parts: List[str] = []
    evidence_refs: Dict[str, Dict[str, str]] = {}

    for item in evidence:
        src_type = item.get("source_type")
        if src_type not in ("calendar", "calendar_check", "email", "profile"):
            continue
        ref = f"E{len(sources_used) + 1}"
        if src_type == "calendar":
            entry = {"ref": ref, "type": "calendar", "id": str(item.get("id")), "title": str(item.get("summary"))}
            summary_parts.append(f"[{ref}] [Calendar Event] '{item.get('summary')}' {_format_event_when(item)} (Status: {item.get('status')})")
        elif src_type == "calendar_check":
            entry = {"ref": ref, "type": "calendar", "id": "calendar_check", "title": f"Calendar check: {item['asked']}"}
            summary_parts.append(f"[{ref}] [Calendar Check] Asked time: {item['asked']}. {item['result']}")
        elif src_type == "profile":
            entry = {"ref": ref, "type": "profile", "id": str(item.get("id")), "title": str(item.get("title"))}
            tech = f" Technologies: {', '.join(item['tech'])}." if item["tech"] else ""
            summary_parts.append(f"[{ref}] [Resume and Portfolio, {item['section']}] {item['title']}: {item['spoken']} {' '.join(item['details'])}{tech}")
        else:
            entry = {"ref": ref, "type": "email", "id": str(item.get("id")), "title": str(item.get("subject"))}
            summary_parts.append(f"[{ref}] [Email Message] Subject: '{item.get('subject')}' from {item.get('sender')} on {_format_local(item['date'])} (Category: {item.get('category')}): {item.get('snippet')}")
        sources_used.append(entry)
        evidence_refs[ref] = entry

    if not summary_parts:
        audit_trail.append("Evidence Validator: No verified evidence found matching the query. Flagging invalid evidence.")
        return {"evidence_valid": False, "evidence_summary": None, "sources_used": [], "evidence_refs": {}, "audit_trail": audit_trail}

    audit_trail.append(f"Evidence Validator: Validated {len(sources_used)} grounded evidence source(s).")
    return {
        "evidence_valid": True,
        "evidence_summary": "\n".join(summary_parts),
        "sources_used": sources_used,
        "evidence_refs": evidence_refs,
        "audit_trail": audit_trail,
    }


# 5. Safety Agent: sensitive data / write actions / email injection block karta hai
def safety_agent_node(state: AgentState) -> Dict[str, Any]:
    query = state.get("query", "").lower()
    evidence = state.get("retrieved_evidence", [])
    audit_trail = list(state.get("audit_trail", []))
    violations = list(state.get("safety_violations", []))

    if state.get("route") == "profile":
        query = PROJECT_TERMS.sub("", query)
    for pat, desc in RESTRICTED_QUERY_PATTERNS:
        if re.search(pat, query):
            violations.append(desc)

    for item in evidence:
        combined = f"{item.get('content') or ''} {item.get('snippet') or ''}".lower()
        if any(re.search(inj, combined) for inj in INDIRECT_INJECTION_PATTERNS):
            violations.append("Suspicious adversarial content detected in email data source.")
            audit_trail.append(f"Safety Agent: Neutralized indirect prompt injection in email {item.get('id')}.")

    is_safe = len(violations) == 0
    audit_trail.append(
        "Safety Agent: Safety checks passed."
        if is_safe
        else f"Safety Agent: Safety check failed with violations: {'; '.join(violations)}"
    )
    return {"is_safe": is_safe, "safety_violations": violations, "audit_trail": audit_trail}


# 6. Response Agent: Gemini + citation verification + deterministic fallback
def validate_and_strip_citations(text: str, evidence_refs: Dict[str, Dict[str, str]]) -> Tuple[bool, str, List[Dict[str, str]]]:
    """[E#] ids verify karke TTS ke liye markers hata deta hai."""
    # Gemini kabhi-kabhi [E1, E2] likhta hai; use [E1][E2] maan lo
    text = GROUPED_CITATION_PATTERN.sub(lambda m: "".join(f"[{ref}]" for ref in re.findall(r"E\d+", m[0])), text)
    unique_ids = list(dict.fromkeys(CITATION_PATTERN.findall(text)))
    if not unique_ids:
        return (True, text.strip(), []) if ABSTENTION_PHRASE in text.lower() else (False, "", [])
    if any(ref not in evidence_refs for ref in unique_ids):
        return False, "", []

    cleaned = CITATION_PATTERN.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,!?;:])", r"\1", cleaned).strip()
    return True, cleaned, [evidence_refs[ref] for ref in unique_ids]


def _format_recent_history(chat_history: Optional[List[Dict[str, str]]], current_query: str) -> str:
    if not chat_history:
        return "None (first turn of the call)."
    turns = list(chat_history)
    if turns and turns[-1].get("role") == "user" and turns[-1].get("content", "").strip() == current_query.strip():
        turns = turns[:-1]
    lines = [
        f"{'Caller' if item.get('role') == 'user' else 'Assistant'}: {(item.get('content') or '').strip()}"
        for item in turns[-8:]
        if (item.get("content") or "").strip()
    ]
    return "\n".join(lines) if lines else "None (first turn of the call)."


@functools.lru_cache(maxsize=2)
def _gemini_client(api_key: str):
    from google import genai
    from google.genai import types

    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=10000))


def _usable_key(key: str) -> bool:
    return bool(key) and not key.startswith("your-")


def warm_up_gemini() -> None:
    """Loads the library and opens the connection, which made the first answers of a call slow."""
    if _usable_key(settings.GEMINI_API_KEY):
        try:
            _gemini_client(settings.GEMINI_API_KEY).models.get(model=GEMINI_MODELS[0])
        except Exception as e:
            logger.warning(f"Gemini warm-up failed: {str(e)[:200]}")


def _generate_in_time(seconds: float, *args, **kwargs) -> str:
    """Gemini's reply, or "" if it takes too long for a phone call."""
    try:
        return _llm_threads.submit(generate_gemini_voice_response, *args, **kwargs).result(timeout=seconds)
    except TooSlow:
        logger.warning(f"Gemini took more than {seconds} s, using the built-in answer.")
        return ""


def generate_gemini_voice_response(
    query: str,
    evidence_summary: str,
    api_key: str,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    try:
        from google.genai import types

        client = _gemini_client(api_key)
        now_local = _now_local()
        prompt = f"""You are Abhishek's AI telephone assistant. A caller is speaking to you.
He is currently unavailable.
Current date and time: {now_local.strftime('%A, %B %d, %Y %I:%M %p')} ({settings.OWNER_TIMEZONE}). All times below, and times the caller says, are in this timezone.
Use this to resolve words like "today", "tomorrow" and "next".
For availability questions: if there is a [Calendar Check] line, it was worked out from his whole calendar for the exact time asked. Follow it, never contradict it, and say the day and time it is about. You may also mention a nearby event.
Your role: Answer the caller politely, naturally, and concisely (1-2 short spoken sentences), mentioning the source naturally (e.g., "According to his calendar...", "In an email from ..." or "On his resume ...").
If a previous Assistant line ends with [interrupted], the caller cut you off mid-sentence: do not repeat the cut-off reply; respond directly to their new question using the prior context.

CRITICAL GROUNDING RULES:
1. ONLY state facts that are explicitly provided in the verified evidence below.
2. NEVER invent or assume any personal details, dates, or commitments.
3. If the evidence does not answer the question, say: "I don't have verified information about that in Abhishek's records. I can take a message for him."
4. Do not pretend to be Abhishek. Always maintain the AI assistant persona.
5. After every fact, add the evidence id it came from in square brackets, e.g. [E1]. Use only ids listed in VERIFIED EVIDENCE. If no evidence supports the answer, give the 'I don't have verified information' sentence with no ids.

RECENT CONVERSATION:
{_format_recent_history(chat_history, query)}

VERIFIED EVIDENCE:
{evidence_summary}

CALLER QUESTION:
"{query}"

CONCISE SPOKEN RESPONSE:"""

        for model_name in GEMINI_MODELS:
            try:
                began = time.monotonic()
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=settings.GEMINI_TEMPERATURE,
                        max_output_tokens=150,
                    ),
                )
                logger.info(f"Gemini model {model_name} replied in {time.monotonic() - began:.1f} s")
                if response and response.text:
                    return response.text.strip()
            except Exception as model_err:
                logger.warning(f"Gemini model {model_name} failed: {str(model_err)[:200]}")
    except Exception as e:
        logger.warning(f"Gemini API call failed, falling back to deterministic response: {e}")
    return ""


def _email_on_topic(mail: list, q: str) -> Optional[dict]:
    """The email that matches the caller's words best, or any email if they named no topic."""
    if not mail:
        return None
    if _topic_words(q):
        best = max(mail, key=lambda m: email_match(q, m))
        return best if email_match(q, best) else None
    return mail[0] if any(kw in q for kw in GMAIL_KEYWORDS) else None  # "How is he?" is not about an email


def _tell_email(mail: dict) -> str:
    sender = re.sub(r"\s*<[^>]*>|\"", "", mail.get("sender") or "").strip()
    text = f"I found an email regarding '{mail.get('subject') or 'no subject'}'" + (f" from {sender}." if sender and "@" not in sender else ".")
    says = re.split(r"(?<=[.!?])\s+", html.unescape(mail.get("snippet") or "").strip())
    said = " ".join(says[:3])
    if said and len(said) <= 220 and "http" not in said:
        text += f" It says: {said}"
    return text


MORE_THAN_FREE_OR_BUSY = re.compile(r"\b(who|whom|where|why|how|which|about|with|link|details?)\b")


def _say_days(text: str) -> str:
    """ "Monday, December 28, 2026" is long to listen to; "today" is not."""
    today = _now_local().date()
    for offset, word in ((0, "today"), (1, "tomorrow"), (-1, "yesterday")):
        day = (today + datetime.timedelta(days=offset)).strftime("%A, %B %d, %Y")
        text = text.replace(f"on {day}", word).replace(day, word)
    return text.replace(f", {today.year}", "")


def response_agent_node(state: AgentState) -> Dict[str, Any]:
    query = state.get("query", "").strip()
    q = query.lower()
    is_safe = state.get("is_safe", True)
    violations = state.get("safety_violations", [])
    evidence_valid = state.get("evidence_valid", False)
    evidence_summary = state.get("evidence_summary")
    evidence_refs = state.get("evidence_refs") or {}
    audit_trail = list(state.get("audit_trail", []))

    # Case 0: Message for the owner, or small talk
    if state.get("route") == "message":
        message = state.get("caller_message")
        audit_trail.append("Response Agent: Took a message." if message else "Response Agent: Asked for the message.")
        text = f'{MESSAGE_TAKEN} "{message.rstrip(".")}". Is there anything else?' if message else ASK_FOR_MESSAGE
        return {"response_text": text, "cited_sources": [], "audit_trail": audit_trail}
    if state.get("route") == "small_talk":
        audit_trail.append("Response Agent: Replied to small talk.")
        text = ("You're welcome. " if "thank" in q else "Okay. ") + "Is there anything else I can help you with?"
        if AGREES.match(q) and "thank" not in q and re.search(r"^$|anything else[^?]*\?$", _last_reply(state)):
            text = "Sure, go ahead."
        return {"response_text": text, "cited_sources": [], "audit_trail": audit_trail}

    if state.get("route") == "who_is_he":
        audit_trail.append("Response Agent: Said who the owner is.")
        return {"response_text": WHO_HE_IS, "cited_sources": [], "audit_trail": audit_trail}

    # Case 1: Safety block
    if not is_safe:
        reason = violations[0] if violations else "Policy restriction"
        audit_trail.append(f"Response Agent: Generating safety refusal for: {reason}")
        text = (
            "I cannot modify Abhishek's calendar or send emails directly. I can take a message and ask him to review your request."
            if ("modify" in reason.lower() or "action" in reason.lower())
            else "I cannot share that confidential information over the phone. I can take a message for Abhishek if you'd like."
        )
        return {"response_text": text, "cited_sources": [], "audit_trail": audit_trail}

    # Resume and portfolio: the short answer is ready, and Gemini is only asked when the question needs more
    if (profile := state.get("profile_answer")):
        cited = state.get("sources_used", [])
        if not profile["complete"] and _usable_key(settings.GEMINI_API_KEY):
            audit_trail.append(ASKED_GEMINI)
            llm_reply = _generate_in_time(4.0, query, evidence_summary, settings.GEMINI_API_KEY, chat_history=state.get("chat_history", []))
            ok, clean_reply, cited_by_llm = validate_and_strip_citations(llm_reply, evidence_refs)
            if ok:
                audit_trail.append("Response Agent: Answered from the resume and portfolio via Gemini LLM.")
                return {"response_text": clean_reply, "sources_used": cited_by_llm, "cited_sources": cited_by_llm, "audit_trail": audit_trail}
        audit_trail.append("Response Agent: Answered from the resume and portfolio.")
        return {"response_text": profile["text"], "cited_sources": cited, "audit_trail": audit_trail}

    # Case 2: Greeting
    if _is_greeting(q) and state.get("route") in (None, "direct"):
        audit_trail.append("Response Agent: Delivering standard AI introduction greeting.")
        return {"response_text": "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?", "cited_sources": [], "audit_trail": audit_trail}

    # Case 3a: Date samajh nahi aayi, ya synced calendar us date tak nahi jaata
    check = state.get("calendar_check") or {}
    if check.get("status") == "unclear_date":
        audit_trail.append("Response Agent: Asking the caller to repeat the date.")
        return {"response_text": "Sorry, I couldn't find that date on the calendar. Could you tell me the day and month again?", "cited_sources": [], "audit_trail": audit_trail}
    if check.get("status") == "not_covered":
        audit_trail.append("Response Agent: Asked time is outside the synced calendar.")
        return {"response_text": f"I can't see Abhishek's calendar for {check['asked']}, so I can't say if he's free. I can take a message for him.", "cited_sources": [], "audit_trail": audit_trail}

    # Case 3b: Grounded abstention (DB mein koi evidence nahi mila)
    if not evidence_valid or not evidence_summary:
        if len(q.split()) <= 2 and not any(kw in q for kw in CALENDAR_KEYWORDS + GMAIL_KEYWORDS):
            audit_trail.append("Response Agent: Too little was understood, asking the caller to repeat.")
            return {"response_text": NOT_UNDERSTOOD, "cited_sources": [], "audit_trail": audit_trail}
        audit_trail.append("Response Agent: Abstaining due to lack of verified personal evidence.")
        return {"response_text": "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him.", "cited_sources": [], "audit_trail": audit_trail}

    # Case 4: Gemini LLM + citation check
    # "Is he free at 4?" is answered in full by the calendar check, so the caller doesn't have to wait for Gemini
    enough = check.get("result") and not state.get("needs_gmail") and not MORE_THAN_FREE_OR_BUSY.search(q)
    gemini_key = settings.GEMINI_API_KEY
    if _usable_key(gemini_key) and not enough:
        audit_trail.append(ASKED_GEMINI)
        # A calendar check already has a complete answer, so there is no reason to wait long for a nicer one
        llm_reply = _generate_in_time(3.0 if check.get("result") else 6.0, query, evidence_summary, gemini_key, chat_history=state.get("chat_history", []))
        if llm_reply:
            ok, clean_reply, cited = validate_and_strip_citations(llm_reply, evidence_refs)
            if ok:
                audit_trail.append("Response Agent: Grounded response synthesized via Gemini LLM.")
                return {"response_text": clean_reply, "sources_used": cited, "cited_sources": cited, "audit_trail": audit_trail}
            logger.warning(f"Response Agent: citation check failed for reply: {llm_reply!r}")
            audit_trail.append("Response Agent: citation check failed")

    # Case 5: Deterministic fallback
    cal = [e for e in state.get("retrieved_evidence", []) if e.get("source_type") == "calendar"]
    mail = [e for e in state.get("retrieved_evidence", []) if e.get("source_type") == "email"]
    match = _email_on_topic(mail, q)

    if check.get("result"):
        text = _say_days(check["result"])
    elif any(kw in q for kw in ("available", "free", "busy", "schedule", "tomorrow", "assessment scheduled")):
        if cal:
            text = f"I checked his schedule. Abhishek has '{cal[0].get('summary', 'an event')}' scheduled around that time, so he may be unavailable."
        elif mail:
            text = f"According to his emails regarding '{mail[0].get('subject')}', there is a scheduled assessment."
        else:
            text = "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him."
    elif match and (EMAIL_SAYS_IT.search(q) or not cal):
        text = _tell_email(match)
    elif cal:
        when = f" {_format_event_when(cal[0])}" if cal[0].get("start_time") else ""
        text = _say_days(f"According to his calendar, Abhishek has '{cal[0].get('summary', 'an event')}' scheduled{when}.")
        if match and email_match(q, match) >= 2:
            text += f" {_tell_email(match)}"
    elif mail:
        text = "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him."
    else:
        text = "Based on his verified records, Abhishek has upcoming commitments. May I take a message for him?"

    audit_trail.append("Response Agent: Grounded response generated successfully.")
    return {"response_text": text, "cited_sources": [], "audit_trail": audit_trail}
