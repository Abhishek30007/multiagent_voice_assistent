# Date aur time calculations ke liye datetime module import kar rahe hain
import datetime
# Regular expression module import kar rahe hain
import re
# Type hints import kar rahe hain (Dict, Any, Tuple, Optional)
from typing import Dict, Any, Tuple, Optional
# LangChain runnable config
from langchain_core.runnables import RunnableConfig
# LangGraph state schema import
from app.agent.state import AgentState
# Database helper function jo Calendar table se events dhoondhega
from app.agent.tools.retrieval_tools import search_calendar_records
# Fallback database session factory
from app.core.database import AsyncSessionLocal
# Logger
from app.core.logger import logger


# parse_time_window_from_query: Caller ke bole gaye time (e.g. "tomorrow at 4pm") ko exact UTC start aur end date-time mein convert karta hai
def parse_time_window_from_query(query: str) -> Tuple[Optional[datetime.datetime], Optional[datetime.datetime]]:
    """Resolve temporal references in caller query to UTC start and end bounds."""
    # Current UTC time nikalte hain
    now = datetime.datetime.now(datetime.timezone.utc)
    query_lower = query.lower()

    has_date_keyword = False
    target_date = now.date()
    
    # Agar caller ne bola "tomorrow" (kal), toh target date = aaj + 1 din
    if "tomorrow" in query_lower:
        target_date = target_date + datetime.timedelta(days=1)
        has_date_keyword = True
    # Agar caller ne bola "yesterday" (beeta kal), toh target date = aaj - 1 din
    elif "yesterday" in query_lower:
        target_date = target_date - datetime.timedelta(days=1)
        has_date_keyword = True
    # Agar caller ne bola "today" (aaj)
    elif "today" in query_lower:
        has_date_keyword = True

    # Check karte hain kya query mein specific ghanta diya hai jaise "4 pm", "16:00", "4:00 pm"
    hour_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", query_lower)
    if hour_match:
        hour = int(hour_match.group(1))                  # Ghanta nikala
        minute = int(hour_match.group(2) or 0)          # Minute nikala (default 0)
        meridiem = hour_match.group(3)                  # am ya pm

        # 12-hour clock ko 24-hour clock mein convert karte hain
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0

        # Exact target datetime banaya
        target_dt = datetime.datetime(
            target_date.year, target_date.month, target_date.day,
            hour, minute, 0, tzinfo=datetime.timezone.utc
        )
        # Search window: Uss target time se 1 ghanta pehle se lekar 2 ghante baad tak ka interval check karo
        return target_dt - datetime.timedelta(hours=1), target_dt + datetime.timedelta(hours=2)

    # Agar specific hour nahi diya par "tomorrow" ya "today" bola hai, toh poore din ka search range lo
    if has_date_keyword:
        start_dt = datetime.datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0, tzinfo=datetime.timezone.utc)
        end_dt = datetime.datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59, tzinfo=datetime.timezone.utc)
        return start_dt, end_dt

    # Agar koi specific din mention nahi kiya (jaise "When is his next interview?"), toh pichle 1 din se lekar agle 90 dino tak check karo
    # Note: window abhi se shuru hota hai, taaki "next" questions mein past events na aayein
    return now, now + datetime.timedelta(days=90)


# calendar_agent_node: Yeh agent database mein saved Google Calendar events ko check karta hai
async def calendar_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    """Calendar Agent: queries stored calendar events in PostgreSQL for schedule facts."""
    
    # Caller ki query nikalte hain
    query = state.get("query", "")
    # Audit trail nikalte hain
    audit_trail = list(state.get("audit_trail", []))
    # Pehle se collect kiya hua evidence nikalte hain
    retrieved_evidence = list(state.get("retrieved_evidence", []))

    # Config se database session aur user_id nikalte hain
    configurable = config.get("configurable", {})
    session = configurable.get("db_session")
    user_id = configurable.get("user_id", 1)

    # Query ko parse karke start aur end time bounds nikalte hain
    start_window, end_window = parse_time_window_from_query(query)

    # Search words extract karte hain aur stop words hatate hain
    words = re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", query.lower())
    stop_words = {
        "is", "abhishek", "available", "at", "for", "the", "a", "an", "tomorrow", "today", "yesterday",
        "schedule", "free", "busy", "does", "did", "have", "has", "any", "what", "when", "where", "who",
        "his", "him", "there", "are", "was", "will", "can", "could", "would", "and", "with", "about",
        "morning", "afternoon", "evening", "night", "noon", "tonight", "time", "next", "this", "week",
        "day", "calendar", "plans", "plan", "doing", "event", "events",
    }
    query_terms = [w for w in words if w not in stop_words]

    # Database query function
    async def _query_with_session(s):
        records = await search_calendar_records(
            session=s,
            user_id=user_id,
            start_time=start_window,
            end_time=end_window,
            query_terms=query_terms if query_terms else None,
            limit=5,  # Maximum 5 events nikalenge
        )
        # Keyword filter ne kuch nahi diya toh poori time window ke events lo
        # (availability questions ke liye window ke saare events relevant hain)
        if not records and query_terms:
            records = await search_calendar_records(
                session=s,
                user_id=user_id,
                start_time=start_window,
                end_time=end_window,
                query_terms=None,
                limit=5,
            )
        return records

    try:
        # Agar session active hai toh use karo
        if session:
            records = await _query_with_session(session)
        # Warna fallback session create karo
        else:
            async with AsyncSessionLocal() as fallback_s:
                records = await _query_with_session(fallback_s)

        # Mile huye events ko evidence mein add karo
        retrieved_evidence.extend(records)
        audit_trail.append(f"Calendar Agent: Retrieved {len(records)} relevant calendar event(s).")
    except Exception as e:
        logger.error(f"Calendar Agent retrieval error: {e}")
        audit_trail.append(f"Calendar Agent encountered error: {str(e)}")

    # State update karne ke liye return karo
    return {
        "retrieved_evidence": retrieved_evidence,  # Updated evidence
        "audit_trail": audit_trail,                # Updated audit log
    }
