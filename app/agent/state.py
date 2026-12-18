# typing module se type hints import kar rahe hain taaki code mein data types clear rahein
from typing import List, Dict, Any, Optional
# TypedDict import kar rahe hain taaki dictionary ka ek fixed schema / structure define kar sakein
from typing_extensions import TypedDict


# AgentState: Yeh LangGraph ki shared diary/notebook hai.
# Har agent is notebook se data padhta hai aur apna naya data isme likhta hai.
class AgentState(TypedDict):
    """Execution state of the LangGraph multi-agent telephone representative."""
    
    # ------------------ Caller Context (Phone call ki basic jankari) ------------------
    # Caller ne phone call par kya pucha/bola (speech-to-text ban kar yahan aayega)
    query: str
    
    # Caller ka telephone number (jaise "+919876543210")
    caller_phone: Optional[str]
    
    # Is specific phone call ki unique ID taaki logging aur tracking ho sake
    call_id: Optional[str]
    
    # Ongoing call mein user aur AI ke beech pichle turns ki poori conversation history
    chat_history: List[Dict[str, str]]

    # ------------------ Routing and Orchestration (Aage kahan jaana hai) ------------------
    # Supervisor decide karega ki agla node kaunsa hoga: "gmail", "calendar", "both", "direct", ya "safety_block"
    route: Optional[str]
    
    # Kya query ka javab dene ke liye Google Calendar check karne ki zaroorat hai? (True/False)
    needs_calendar: bool
    
    # Kya query ka javab dene ke liye Gmail emails check karne ki zaroorat hai? (True/False)
    needs_gmail: bool

    # ------------------ Retrieved Evidence Grounding (Sachha data jo DB se mila) ------------------
    # Database se nikale gaye verified Calendar events aur Email messages ki list
    retrieved_evidence: List[Dict[str, Any]]
    
    # Kya database mein caller ki query se match hone wala sachha proof mila? (Anti-hallucination check)
    evidence_valid: bool
    
    # Retrieved evidence ka plain text summary jo LLM ko prompt mein diya jaayega
    evidence_summary: Optional[str]

    # Mapping of evidence reference id (e.g. "E1") -> source metadata dict
    evidence_refs: Dict[str, Dict[str, str]]

    # ------------------ Safety, Policy, and Security Checks ------------------
    # Kya yeh query safe hai aur saare security rules pass kar chuki hai?
    is_safe: bool
    
    # Agar koi policy violate hui (jaise password maangna ya meeting cancel karna), toh uski list yahan aayegi
    safety_violations: List[str]
    
    # Kya caller ne jailbreak ya prompt-injection hack karne ki koshish ki? (True/False)
    is_injection_attempt: bool

    # ------------------ Final Output (Phone par bola jaane wala dialogue) ------------------
    # AI dwara banaya gaya final javab jo text-to-speech ke zariye caller ko sunaya jaayega
    response_text: str
    
    # Javab formulate karne mein kaun-kaun se calendar events ya emails ka reference liya gaya
    sources_used: List[Dict[str, str]]

    # Sources actually cited by the LLM response (validated [E#] refs)
    cited_sources: List[Dict[str, str]]
    
    # Har step ka audit log / trail taaki pata chal sake kis agent ne kab kya kiya
    audit_trail: List[str]


def new_agent_state(
    query: str,
    caller_phone: Optional[str] = None,
    call_id: Optional[str] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    audit_trail: Optional[List[str]] = None,
) -> AgentState:
    """Build a fresh AgentState for one caller question, with every field at its default."""
    return AgentState(
        query=query,
        caller_phone=caller_phone,
        call_id=call_id,
        chat_history=list(chat_history or []),
        route=None,
        needs_calendar=False,
        needs_gmail=False,
        retrieved_evidence=[],
        evidence_valid=False,
        evidence_summary=None,
        evidence_refs={},
        is_safe=True,
        safety_violations=[],
        is_injection_attempt=False,
        response_text="",
        sources_used=[],
        cited_sources=[],
        audit_trail=list(audit_trail or []),
    )
