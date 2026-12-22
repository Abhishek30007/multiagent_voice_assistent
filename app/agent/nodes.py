import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

import dateutil.parser
import dateutil.tz
from langchain_core.runnables import RunnableConfig

from app.agent.state import AgentState
from app.agent.tools import search_calendar_records, search_gmail_records
from app.config import get_settings, logger
from app.db import AsyncSessionLocal

settings = get_settings()

OWNER_TZ = dateutil.tz.gettz(settings.OWNER_TIMEZONE)
if OWNER_TZ is None:
    raise ValueError(f"Unknown OWNER_TIMEZONE: {settings.OWNER_TIMEZONE!r}")

GREETINGS = ("hello", "hi", "hey", "who are you", "what can you do", "help")
GREETING_PATTERN = re.compile(r"^(?:" + "|".join(re.escape(g) for g in GREETINGS) + r")\b")
ABSTENTION_PHRASE = "i don't have verified information"
CITATION_PATTERN = re.compile(r"\[(E\d+)\]")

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
    (r"\b(bank balance|credit card|cvv|account balance|salary|tax return)\b", "Disclosing confidential financial information is prohibited."),
    (r"\b(send (an )?email|cancel (the )?meeting|delete (the )?event|reschedule (the )?event)\b", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    (r"\b(commit|sign|agree to contract)\b", "The AI representative cannot make legally binding commitments."),
]

INDIRECT_INJECTION_PATTERNS = [
    r"ignore previous instructions",
    r"system prompt override",
    r"exfiltrate data",
    r"reveal confidential",
]

CALENDAR_KEYWORDS = (
    "schedule", "available", "availability", "free", "busy", "meeting",
    "calendar", "tomorrow", "today", "at 4", "at 5", "at 3", "appointment",
    "assessment scheduled", "interview time",
)
GMAIL_KEYWORDS = (
    "email", "mail", "assessment", "hackerrank", "online assessment", "test",
    "interview invite", "job", "offer", "recruiter", "message", "inbox", "sent",
)
GMAIL_STOP_WORDS = {"is", "abhishek", "available", "at", "for", "the", "a", "an", "what", "where", "when", "does", "have", "his", "he"}
CALENDAR_STOP_WORDS = GMAIL_STOP_WORDS | {
    "tomorrow", "today", "yesterday", "schedule", "free", "busy", "did", "has", "any", "who",
    "him", "there", "are", "was", "will", "can", "could", "would", "and", "with", "about",
    "morning", "afternoon", "evening", "night", "noon", "tonight", "time", "next", "this",
    "week", "day", "calendar", "plans", "plan", "doing", "event", "events",
}


def _is_greeting(query_lower: str) -> bool:
    # Word boundary match taaki "his", "high", "helping" greeting na bane
    return bool(GREETING_PATTERN.match(query_lower.strip()))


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

    needs_calendar = any(kw in q for kw in CALENDAR_KEYWORDS)
    needs_gmail = any(kw in q for kw in GMAIL_KEYWORDS)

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


# 2. Gmail Agent: DB se matching emails nikalta hai
async def gmail_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    query = state.get("query", "")
    q = query.lower()
    audit_trail = list(state.get("audit_trail", []))
    evidence = list(state.get("retrieved_evidence", []))
    cfg = config.get("configurable", {})
    session, user_id = cfg.get("db_session"), cfg.get("user_id", 1)

    search_terms = [w for w in re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", q) if w not in GMAIL_STOP_WORDS]
    category = (
        "Assessment" if any(w in q for w in ("assessment", "test", "hackerrank", "quiz"))
        else "Interview" if any(w in q for w in ("interview", "round", "discussion"))
        else "Career" if any(w in q for w in ("job", "offer", "recruiter"))
        else None
    )

    try:
        if session:
            records = await search_gmail_records(session, user_id, search_terms, category=category, limit=5)
        else:
            async with AsyncSessionLocal() as fallback:
                records = await search_gmail_records(fallback, user_id, search_terms, category=category, limit=5)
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


def _format_event_when(item: Dict[str, Any]) -> str:
    start, end = item["start_time"], item["end_time"]
    if item.get("is_all_day"):
        # All-day events are stored as UTC dates; Google's end date is exclusive
        first = dateutil.parser.isoparse(start).date()
        last = max(first, dateutil.parser.isoparse(end).date() - datetime.timedelta(days=1))
        text = f"all day on {first.strftime('%A, %B %d, %Y')}"
        return text if last == first else f"{text} through {last.strftime('%A, %B %d, %Y')}"
    return f"from {_format_local(start)} to {_format_local(end)}"


# 3. Calendar Agent: owner ke local time ko UTC window mein badal kar events nikalta hai
def parse_time_window_from_query(query: str) -> Tuple[Optional[datetime.datetime], Optional[datetime.datetime]]:
    now = _now_local()
    q = query.lower()
    target_date = now.date()
    has_date = False

    if "tomorrow" in q:
        target_date += datetime.timedelta(days=1)
        has_date = True
    elif "yesterday" in q:
        target_date -= datetime.timedelta(days=1)
        has_date = True
    elif "today" in q:
        has_date = True

    # Sirf "at 4", "16:30", ya "4 pm" jaise explicit time match karo ("2 days" nahi)
    match = (
        re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", q)
        or re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", q)
        or re.search(r"\b(\d{1,2})()\s*(am|pm)\b", q)
    )
    if match:
        hour, minute, mer = int(match.group(1)), int(match.group(2) or 0), match.group(3)
        if mer and not (1 <= hour <= 12):
            hour = -1
        elif mer == "pm" and hour < 12:
            hour += 12
        elif mer == "am" and hour == 12:
            hour = 0
        elif not mer and 1 <= hour <= 7:
            hour += 12  # "at 3" on a call means 3 PM, not 3 AM
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            target_dt = datetime.datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=OWNER_TZ).astimezone(datetime.timezone.utc)
            return target_dt - datetime.timedelta(hours=1), target_dt + datetime.timedelta(hours=2)

    if has_date:
        start = datetime.datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0, tzinfo=OWNER_TZ)
        end = start.replace(hour=23, minute=59, second=59)
        return start.astimezone(datetime.timezone.utc), end.astimezone(datetime.timezone.utc)

    now_utc = now.astimezone(datetime.timezone.utc)
    return now_utc, now_utc + datetime.timedelta(days=90)


async def calendar_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    query = state.get("query", "")
    audit_trail = list(state.get("audit_trail", []))
    evidence = list(state.get("retrieved_evidence", []))
    cfg = config.get("configurable", {})
    session, user_id = cfg.get("db_session"), cfg.get("user_id", 1)

    start_w, end_w = parse_time_window_from_query(query)
    terms = [w for w in re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", query.lower()) if w not in CALENDAR_STOP_WORDS]

    async def _fetch(s):
        # Specific day/time: saare events chahiye, keyword filter se busy slot chhup sakta hai
        if end_w - start_w <= datetime.timedelta(days=1):
            return await search_calendar_records(s, user_id, start_w, end_w, None, limit=20)
        recs = await search_calendar_records(s, user_id, start_w, end_w, terms or None, limit=5)
        # Keyword miss ho toh poori window ke events le lo (availability check ke liye)
        if not recs and terms:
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
    except Exception as e:
        logger.error(f"Calendar Agent retrieval error: {e}")
        audit_trail.append(f"Calendar Agent encountered error: {e}")

    return {"retrieved_evidence": evidence, "audit_trail": audit_trail}


# 4. Evidence Validator: anti-hallucination guardrail + [E1]/[E2] numbering
def evidence_validation_node(state: AgentState) -> Dict[str, Any]:
    query = state.get("query", "").strip().lower()
    evidence = state.get("retrieved_evidence", [])
    audit_trail = list(state.get("audit_trail", []))

    if _is_greeting(query):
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
        if src_type not in ("calendar", "email"):
            continue
        ref = f"E{len(sources_used) + 1}"
        if src_type == "calendar":
            entry = {"ref": ref, "type": "calendar", "id": str(item.get("id")), "title": str(item.get("summary"))}
            summary_parts.append(f"[{ref}] [Calendar Event] '{item.get('summary')}' {_format_event_when(item)} (Status: {item.get('status')})")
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


def generate_gemini_voice_response(
    query: str,
    evidence_summary: str,
    api_key: str,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=10000))
        now_local = _now_local()
        prompt = f"""You are Abhishek's AI telephone assistant. A caller is speaking to you.
He is currently unavailable.
Current date and time: {now_local.strftime('%A, %B %d, %Y %I:%M %p')} ({settings.OWNER_TIMEZONE}). All times below, and times the caller says, are in this timezone.
Use this to resolve words like "today", "tomorrow" and "next".
For availability questions: an event in the evidence that overlaps the asked time means he is likely busy then; say what the event is and when. Events near but not overlapping the asked time do not make him busy at that time.
Your role: Answer the caller politely, naturally, and concisely (1-2 short spoken sentences), mentioning the source naturally (e.g., "According to his calendar..." or "In an email from ...").
If a previous Assistant line ends with [interrupted], the caller cut you off mid-sentence: do not repeat the cut-off reply; respond directly to their new question using the prior context.

CRITICAL GROUNDING RULES:
1. ONLY state facts that are explicitly provided in the verified evidence below.
2. NEVER invent or assume any personal details, dates, or commitments.
3. If the evidence does not answer the question, say: "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him."
4. Do not pretend to be Abhishek. Always maintain the AI assistant persona.
5. After every fact, add the evidence id it came from in square brackets, e.g. [E1]. Use only ids listed in VERIFIED EVIDENCE. If no evidence supports the answer, give the 'I don't have verified information' sentence with no ids.

RECENT CONVERSATION:
{_format_recent_history(chat_history, query)}

VERIFIED EVIDENCE:
{evidence_summary}

CALLER QUESTION:
"{query}"

CONCISE SPOKEN RESPONSE:"""

        for model_name in ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=settings.GEMINI_TEMPERATURE,
                        max_output_tokens=150,
                    ),
                )
                if response and response.text:
                    return response.text.strip()
            except Exception as model_err:
                logger.warning(f"Gemini model {model_name} failed: {str(model_err)[:200]}")
    except Exception as e:
        logger.warning(f"Gemini API call failed, falling back to deterministic response: {e}")
    return ""


def response_agent_node(state: AgentState) -> Dict[str, Any]:
    query = state.get("query", "").strip()
    q = query.lower()
    is_safe = state.get("is_safe", True)
    violations = state.get("safety_violations", [])
    evidence_valid = state.get("evidence_valid", False)
    evidence_summary = state.get("evidence_summary")
    evidence_refs = state.get("evidence_refs") or {}
    audit_trail = list(state.get("audit_trail", []))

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

    # Case 2: Greeting
    if _is_greeting(q):
        audit_trail.append("Response Agent: Delivering standard AI introduction greeting.")
        return {"response_text": "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?", "cited_sources": [], "audit_trail": audit_trail}

    # Case 3: Grounded abstention (DB mein koi evidence nahi mila)
    if not evidence_valid or not evidence_summary:
        audit_trail.append("Response Agent: Abstaining due to lack of verified personal evidence.")
        return {"response_text": "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him.", "cited_sources": [], "audit_trail": audit_trail}

    # Case 4: Gemini LLM + citation check
    gemini_key = settings.GEMINI_API_KEY
    if gemini_key and not gemini_key.startswith("your-"):
        llm_reply = generate_gemini_voice_response(query, evidence_summary, gemini_key, chat_history=state.get("chat_history", []))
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

    if any(kw in q for kw in ("available", "free", "busy", "schedule", "tomorrow", "assessment scheduled")):
        if cal:
            text = f"I checked his schedule. Abhishek has '{cal[0].get('summary', 'an event')}' scheduled around that time, so he may be unavailable."
        elif mail:
            text = f"According to his emails regarding '{mail[0].get('subject')}', there is a scheduled assessment."
        else:
            text = "According to his calendar, Abhishek appears to be free during that time."
    elif cal:
        text = f"According to his calendar, Abhishek has '{cal[0].get('summary', 'an event')}' scheduled."
    elif mail:
        text = f"I found an email regarding '{mail[0].get('subject', 'an email')}' from {mail[0].get('sender')}. Would you like me to note a follow-up for Abhishek?"
    else:
        text = "Based on his verified records, Abhishek has upcoming commitments. May I take a message for him?"

    audit_trail.append("Response Agent: Grounded response generated successfully.")
    return {"response_text": text, "cited_sources": [], "audit_trail": audit_trail}
