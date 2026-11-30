# Regex module import kar rahe hain keywords dhoondhne ke liye
import re
# Type hints import kar rahe hain
from typing import Dict, Any
# LangChain ka RunnableConfig import kar rahe hain (database session aur user ID pass karne ke liye)
from langchain_core.runnables import RunnableConfig
# LangGraph state schema import kar rahe hain
from app.agent.state import AgentState
# Database helper function jo PostgreSQL/SQLite se emails search karega
from app.agent.tools.retrieval_tools import search_gmail_records
# Database session factory (agar direct DB session na mile toh fallback ke liye)
from app.core.database import AsyncSessionLocal
# Logger import kar rahe hain errors log karne ke liye
from app.core.logger import logger


# gmail_agent_node: Yeh agent database mein saved Gmail messages ko search karta hai
async def gmail_agent_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
    """Gmail Agent: queries ingested email records in PostgreSQL for relevant facts."""
    
    # Caller ne jo bola woh state se nikala
    query = state.get("query", "")
    # Purana audit log nikalte hain taaki isme nayi entry jod sakein
    audit_trail = list(state.get("audit_trail", []))
    # Pehle se collect kiya hua evidence (jaise calendar events) nikalte hain
    retrieved_evidence = list(state.get("retrieved_evidence", []))

    # Config se database session aur account owner ka user_id nikalte hain
    configurable = config.get("configurable", {})
    session = configurable.get("db_session")
    user_id = configurable.get("user_id", 1)

    # Common words (stop words) jo search mein bekar hote hain, unhe ignore karenge
    stop_words = {"is", "abhishek", "available", "at", "for", "the", "a", "an", "what", "where", "when", "does", "have", "his", "he"}
    # Caller ki query se 3 ya usse zyada letters ke words extract karte hain
    words = re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", query.lower())
    # Stop words hata kar sirf main search keywords bachaate hain
    search_terms = [w for w in words if w not in stop_words]

    # Email ki category pehchante hain (Assessment, Interview, ya Career)
    category = None
    if any(w in query.lower() for w in ["assessment", "test", "hackerrank", "quiz"]):
        category = "Assessment"
    elif any(w in query.lower() for w in ["interview", "round", "discussion"]):
        category = "Interview"
    elif any(w in query.lower() for w in ["job", "offer", "recruiter"]):
        category = "Career"

    # Helper function jo database query execute karta hai
    async def _query_with_session(s):
        return await search_gmail_records(
            session=s,
            user_id=user_id,
            query_terms=search_terms,
            category=category,
            limit=5,  # Maximum top 5 relevant emails nikalenge
        )

    try:
        # Agar graph caller ne active DB session pass kiya hai toh use karo
        if session:
            records = await _query_with_session(session)
        # Agar session nahi mila toh naya fallback async session bana kar query karo
        else:
            async with AsyncSessionLocal() as fallback_s:
                records = await _query_with_session(fallback_s)

        # Jo emails database se mile, unhe evidence list mein append karo
        retrieved_evidence.extend(records)
        # Audit log mein note karo kitne emails mile
        audit_trail.append(f"Gmail Agent: Retrieved {len(records)} relevant email message(s).")
    except Exception as e:
        # Agar koi database error aati hai toh crash mat hone do, log karo
        logger.error(f"Gmail Agent retrieval error: {e}")
        audit_trail.append(f"Gmail Agent encountered error: {str(e)}")

    # State update karne ke liye return karo
    return {
        "retrieved_evidence": retrieved_evidence,  # Emails ke saath updated evidence
        "audit_trail": audit_trail,                # Updated audit log
    }
