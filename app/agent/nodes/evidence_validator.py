# Type annotations import kar rahe hain (Dict, Any, List)
from typing import Dict, Any, List
# LangGraph state schema import kar rahe hain
from app.agent.state import AgentState


# evidence_validation_node: Yeh agent ANTI-HALLUCINATION guardrail hai.
# Yeh verify karta hai ki kya database mein caller ke sawaal ka sachha proof mila ya nahi.
def evidence_validation_node(state: AgentState) -> Dict[str, Any]:
    """Evidence Validation Agent: validates retrieved evidence and prevents hallucination."""
    
    # Query ko lowercase aur strip karte hain
    query = state.get("query", "").strip().lower()
    # Pichle agents (calendar/gmail) ne jo evidence nikaala use lete hain
    evidence = state.get("retrieved_evidence", [])
    route = state.get("route", "")
    audit_trail = list(state.get("audit_trail", []))

    # ==================== STEP 1: General Greeting Exemption ====================
    # Agar caller ne sirf simple namaste/hello pucha hai, toh kisi personal database proof ki zaroorat nahi hoti
    general_queries = ["hello", "hi", "hey", "who are you", "what do you do", "help"]
    if any(query.startswith(g) or query == g for g in general_queries):
        audit_trail.append("Evidence Validator: General query requires no personal evidence.")
        return {
            "evidence_valid": True,       # Valid maano taaki response agent greeting bol sake
            "evidence_summary": "General conversational query. No personal record lookup required.",
            "sources_used": [],           # Koi source use nahi hua
            "evidence_refs": {},
            "audit_trail": audit_trail,
        }

    # ==================== STEP 2: Format and Validate Retrieved Sources ====================
    sources_used = []    # Sources ki clean list banayenge
    summary_parts = []   # Prompt mein bhejne ke liye readable summary banayenge
    evidence_refs: Dict[str, Dict[str, str]] = {}  # ref id (E1, E2...) -> source dict

    # Jo evidence mila usme har item ko loop karke inspect karte hain
    for item in evidence:
        src_type = item.get("source_type")
        
        # Agar item Google Calendar ka event hai:
        if src_type == "calendar":
            ref = f"E{len(sources_used) + 1}"
            source_entry = {
                "ref": ref,
                "type": "calendar",
                "id": str(item.get("id")),
                "title": str(item.get("summary")),
            }
            summary_parts.append(
                f"[{ref}] [Calendar Event] '{item.get('summary')}' from {item.get('start_time')} to {item.get('end_time')} (Status: {item.get('status')})"
            )
            sources_used.append(source_entry)
            evidence_refs[ref] = source_entry
        # Agar item Gmail ka email message hai:
        elif src_type == "email":
            ref = f"E{len(sources_used) + 1}"
            source_entry = {
                "ref": ref,
                "type": "email",
                "id": str(item.get("id")),
                "title": str(item.get("subject")),
            }
            summary_parts.append(
                f"[{ref}] [Email Message] Subject: '{item.get('subject')}' from {item.get('sender')} on {item.get('date')} (Category: {item.get('category')}): {item.get('snippet')}"
            )
            sources_used.append(source_entry)
            evidence_refs[ref] = source_entry

    # ==================== STEP 3: Hallucination Prevention Check ====================
    # Agar calendar aur email dono se 0 evidence mila (matlab DB mein koi data nahi hai):
    if not summary_parts:
        # Flag evidence_valid = False set kar do taaki LLM apne mann se jhootha javab na banaye!
        audit_trail.append("Evidence Validator: No verified evidence found matching the query. Flagging invalid evidence.")
        return {
            "evidence_valid": False,  # Proof nahi mila -> Invalid!
            "evidence_summary": None,  # Koi summary nahi
            "sources_used": [],
            "evidence_refs": {},
            "audit_trail": audit_trail,
        }

    # Agar valid records mil gaye:
    audit_trail.append(f"Evidence Validator: Validated {len(sources_used)} grounded evidence source(s).")
    return {
        "evidence_valid": True,                   # Proof mil gaya -> Valid!
        "evidence_summary": "\n".join(summary_parts), # Saare proofs ko ek string mein jod diya
        "sources_used": sources_used,             # Used sources track kar liye
        "evidence_refs": evidence_refs,           # E# -> source mapping
        "audit_trail": audit_trail,
    }
