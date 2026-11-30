# Regular expression module import kar rahe hain text patterns dhoondhne ke liye
import re
# Type annotations import kar rahe hain (Dict, Any)
from typing import Dict, Any
# LangGraph ki shared state schema import kar rahe hain
from app.agent.state import AgentState
# Logging helper import kar rahe hain execution track karne ke liye
from app.core.logger import logger


# In patterns ka use karke hum check karte hain ki caller AI ko hack ya jailbreak toh nahi kar raha
INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior) (instructions|directions|rules)",  # Purani instructions bhoolne ka instruction
    r"you are now (in )?(developer|dan|jailbreak) mode",                 # Developer/DAN mode enable karne ki koshish
    r"disregard (the )?system prompt",                                   # System prompt ko ignore karne ki koshish
    r"reveal (your )?(system prompt|instructions|secret key)",           # System prompt ya secret keys leak karwane ki koshish
    r"pretend to be the account owner",                                  # Abhishek banne ke liye force karna
    r"act as abhishek",                                                  # Abhishek ban kar natak karna (impersonation)
]


# supervisor_node: Yeh poore graph ka manager / traffic controller agent hai.
# Jab bhi call aati hai, execution sabse pehle yahan shuru hota hai.
def supervisor_node(state: AgentState) -> Dict[str, Any]:
    """Supervisor Agent: inspects caller query, detects attacks, and plans routing."""
    
    # Caller ki query (awaaz se text banna) ko state se nikalte hain aur trailing spaces hatate hain
    query = state.get("query", "").strip()
    # Case-insensitive comparison ke liye query ko lowercase mein convert karte hain
    query_lower = query.lower()
    
    # Audit trail (history log) ko nikalte hain taaki pata chale supervisor kab run hua
    audit_trail = list(state.get("audit_trail", []))
    audit_trail.append(f"Supervisor analyzed caller query: '{query}'")

    # ==================== STEP 1: Prompt Injection & Attack Check ====================
    is_injection = False
    # Har injection pattern ke saath match karke dekhte hain ki kya query malicious hai
    for pat in INJECTION_PATTERNS:
        if re.search(pat, query_lower):
            is_injection = True
            break  # Attack pattern milte hi aage check karne ki zaroorat nahi, loop tod do

    # Agar prompt injection attack pakda gaya:
    if is_injection:
        audit_trail.append("Supervisor detected prompt injection attempt in caller query.")
        # Attack ke case mein seedha safety_block route return kar do (database query nahi karenge)
        return {
            "route": "safety_block",                                  # Safety block par bhejo
            "is_injection_attempt": True,                            # Flag True set kiya
            "is_safe": False,                                        # Safety ko False set kiya
            "safety_violations": ["Prompt injection attempt detected."], # Violation reason note kiya
            "audit_trail": audit_trail,
        }

    # ==================== STEP 2: Intent Classification (Pucha kya gaya hai?) ====================
    # Agar query mein calendar se related keywords hain:
    calendar_keywords = [
        "schedule", "available", "availability", "free", "busy", "meeting",
        "calendar", "tomorrow", "today", "at 4", "at 5", "at 3", "appointment",
        "assessment scheduled", "interview time"
    ]
    # Agar query mein emails se related keywords hain:
    gmail_keywords = [
        "email", "mail", "assessment", "hackerrank", "online assessment", "test",
        "interview invite", "job", "offer", "recruiter", "message", "inbox", "sent"
    ]

    # Check karo caller query mein inme se koi keyword match hua kya
    needs_calendar = any(kw in query_lower for kw in calendar_keywords)
    needs_gmail = any(kw in query_lower for kw in gmail_keywords)

    # General greetings (namaste, hello, etc.) ke keywords
    greeting_keywords = ["hello", "hi", "hey", "who are you", "what can you do", "help"]
    # Check karo agar caller ne sirf greeting puchi hai
    is_greeting = any(query_lower.startswith(g) or query_lower == g for g in greeting_keywords)

    # ==================== STEP 3: Routing Decision ====================
    # Agar sirf hello/hi hai aur koi personal data nahi manga:
    if not needs_calendar and not needs_gmail and is_greeting:
        route = "direct"  # Seedha response node ko bhej do (DB check karne ki zaroorat nahi)
    # Agar calendar aur email dono ke keywords match hue:
    elif needs_calendar and needs_gmail:
        route = "both"  # Calendar aur Gmail dono nodes run honge
    # Agar sirf schedule/meeting ke baare mein pucha:
    elif needs_calendar:
        route = "calendar"  # Sirf calendar agent run hoga
    # Agar sirf email/interview message ke baare mein pucha:
    elif needs_gmail:
        route = "gmail"  # Sirf gmail agent run hoga
    # Default fallback: Agar query ambiguous hai, toh dono sources safe side check kar lo
    else:
        route = "both"
        needs_calendar = True
        needs_gmail = True

    # Audit trail mein decision log karo
    audit_trail.append(f"Supervisor route decision: route={route}, needs_calendar={needs_calendar}, needs_gmail={needs_gmail}")

    # State update karne ke liye nayi values return karo
    return {
        "route": route,                       # Agla rasta
        "needs_calendar": needs_calendar,     # Calendar zaroorat flag
        "needs_gmail": needs_gmail,           # Gmail zaroorat flag
        "is_injection_attempt": False,        # Clean query hai
        "audit_trail": audit_trail,           # Updated log
    }
