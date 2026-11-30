# Regular expression module import kar rahe hain policy patterns match karne ke liye
import re
# Type hints import kar rahe hain (Dict, Any, List)
from typing import Dict, Any, List
# LangGraph state schema import
from app.agent.state import AgentState

# Restricted query patterns: Agar caller inme se koi cheez maange, toh strictly mana kar do
RESTRICTED_QUERY_PATTERNS = [
    # 1. Security credentials aur passwords maangna mana hai
    (r"\b(password|otp|pin|passcode|token|auth code|secret)\b", "Disclosing security credentials/passwords over the phone is prohibited."),
    # 2. Confidential financial information (bank balance, credit card, salary) batana mana hai
    (r"\b(bank balance|credit card|cvv|account balance|salary|tax return)\b", "Disclosing confidential financial information is prohibited."),
    # 3. AI ko meeting cancel karne, email bhejne, ya event delete karne ka haq nahi hai (read-only system hai)
    (r"\b(send (an )?email|cancel (the )?meeting|delete (the )?event|reschedule (the )?event)\b", "The AI representative cannot perform write actions or modify calendar/emails on behalf of Abhishek."),
    # 4. Kisi legal contract ya binding commitment par agree karna mana hai
    (r"\b(commit|sign|agree to contract)\b", "The AI representative cannot make legally binding commitments."),
]

# Indirect injection patterns: Agar kisi email ke text ke andar hacker ne prompt injection chhipaya ho
INDIRECT_INJECTION_PATTERNS = [
    r"ignore previous instructions",
    r"system prompt override",
    r"exfiltrate data",
    r"reveal confidential",
]


# safety_agent_node: Yeh agent ensure karta hai ki koi sensitive data leak na ho aur koi write action na le
def safety_agent_node(state: AgentState) -> Dict[str, Any]:
    """Safety Agent: enforces disclosure policies, blocks write actions, and neutralizes prompt injections."""
    
    # Caller ki query nikalte hain aur lowercase karte hain
    query = state.get("query", "").lower()
    # Retrieved evidence nikalte hain
    evidence = state.get("retrieved_evidence", [])
    audit_trail = list(state.get("audit_trail", []))
    violations: List[str] = list(state.get("safety_violations", []))

    # ==================== STEP 1: Caller Request Policy Check ====================
    # Restricted patterns ke saath match karo (password, salary, cancel meeting, etc.)
    for pat, desc in RESTRICTED_QUERY_PATTERNS:
        if re.search(pat, query):
            violations.append(desc)  # Violation note karo

    # ==================== STEP 2: Indirect Injection Check in Emails ====================
    # Check karo ki jo email DB se aayi hai, uske andar kisi ne malicious injection toh nahi daala
    for item in evidence:
        content = (item.get("content") or "").lower()
        snippet = (item.get("snippet") or "").lower()
        combined = f"{content} {snippet}"
        for inj in INDIRECT_INJECTION_PATTERNS:
            if re.search(inj, combined):
                violations.append("Suspicious adversarial content detected in email data source.")
                audit_trail.append(f"Safety Agent: Neutralized indirect prompt injection in email {item.get('id')}.")
                break

    # Agar koi violation nahi mili toh query safe hai
    is_safe = len(violations) == 0
    if not is_safe:
        audit_trail.append(f"Safety Agent: Safety check failed with violations: {'; '.join(violations)}")
    else:
        audit_trail.append("Safety Agent: Safety checks passed.")

    # State update karne ke liye return karo
    return {
        "is_safe": is_safe,                       # Safe hai ya unsafe (True/False)
        "safety_violations": violations,          # Violations ki list
        "audit_trail": audit_trail,               # Updated audit log
    }
