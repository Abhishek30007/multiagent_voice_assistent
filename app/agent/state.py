from typing import Any, Dict, List, Optional
from typing_extensions import TypedDict


class AgentState(TypedDict):
    """LangGraph ki shared state jo har agent padhta aur update karta hai."""
    query: str
    caller_phone: Optional[str]
    call_id: Optional[str]
    chat_history: List[Dict[str, str]]

    route: Optional[str]
    needs_calendar: bool
    needs_gmail: bool

    retrieved_evidence: List[Dict[str, Any]]
    caller_message: Optional[str]  # what the caller wants passed on
    calendar_check: Optional[Dict[str, Any]]  # free/busy result for the asked time
    profile_answer: Optional[Dict[str, Any]]  # {"text", "complete"} from the resume and portfolio
    evidence_valid: bool
    evidence_summary: Optional[str]
    evidence_refs: Dict[str, Dict[str, str]]  # {"E1": source_dict}

    is_safe: bool
    safety_violations: List[str]
    is_injection_attempt: bool

    response_text: str
    sources_used: List[Dict[str, str]]
    cited_sources: List[Dict[str, str]]
    audit_trail: List[str]


def new_agent_state(
    query: str,
    caller_phone: Optional[str] = None,
    call_id: Optional[str] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    audit_trail: Optional[List[str]] = None,
) -> AgentState:
    return AgentState(
        query=query,
        caller_phone=caller_phone,
        call_id=call_id,
        chat_history=list(chat_history or []),
        route=None,
        needs_calendar=False,
        needs_gmail=False,
        retrieved_evidence=[],
        caller_message=None,
        calendar_check=None,
        profile_answer=None,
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
