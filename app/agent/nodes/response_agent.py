# Regex and standard typing
import re
from typing import Dict, Any, List, Optional, Tuple
# LangGraph state schema
from app.agent.state import AgentState
# Application configuration settings
from app.core.config import get_settings
# Logger
from app.core.logger import logger

# Global settings load karte hain
settings = get_settings()

ABSTENTION_PHRASE = "i don't have verified information"
CITATION_PATTERN = re.compile(r"\[(E\d+)\]")


def validate_and_strip_citations(
    text: str,
    evidence_refs: Dict[str, Dict[str, str]],
) -> Tuple[bool, str, List[Dict[str, str]]]:
    """Validate inline [E#] citations against evidence_refs and strip markers for TTS."""
    raw_ids = CITATION_PATTERN.findall(text)
    unique_ids = list(dict.fromkeys(raw_ids))
    is_abstention = ABSTENTION_PHRASE in text.lower()

    if not unique_ids:
        if is_abstention:
            return True, text.strip(), []
        return False, "", []

    unknown_ids = [ref for ref in unique_ids if ref not in evidence_refs]
    if unknown_ids:
        return False, "", []

    cleaned = CITATION_PATTERN.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,!?;:])", r"\1", cleaned)
    cleaned = cleaned.strip()

    cited_sources = [evidence_refs[ref] for ref in unique_ids]
    return True, cleaned, cited_sources


def _format_recent_history(chat_history: Optional[List[Dict[str, str]]], current_query: str) -> str:
    """Format recent conversation turns for the Gemini prompt, preserving [interrupted] cues."""
    if not chat_history:
        return "None (first turn of the call)."

    turns = list(chat_history)
    # Avoid duplicating the current user query if CallSession already appended it
    if turns and turns[-1].get("role") == "user" and turns[-1].get("content", "").strip() == current_query.strip():
        turns = turns[:-1]

    recent = turns[-8:]
    if not recent:
        return "None (first turn of the call)."

    lines = []
    for item in recent:
        speaker = "Caller" if item.get("role") == "user" else "Assistant"
        content = (item.get("content") or "").strip()
        if content:
            lines.append(f"{speaker}: {content}")
    return "\n".join(lines) if lines else "None (first turn of the call)."


# generate_gemini_voice_response: Google Gemini LLM API call karke natural spoken answer banata hai
def generate_gemini_voice_response(
    query: str,
    evidence_summary: str,
    api_key: str,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Use Gemini 3.5 Flash to synthesize natural grounded spoken response."""
    try:
        # Google genai official client initialize karte hain
        from google import genai
        from google.genai import types
        # 10s per request timeout taaki phone call atak na jaye
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=10000))

        import datetime
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        history_block = _format_recent_history(chat_history, query)

        # Strict grounding prompt: Model ko saaf bataya gaya hai ki sirf verified evidence se bolo
        prompt = f"""You are Abhishek's AI telephone assistant. A caller is speaking to you.
He is currently unavailable.
Current date and time (UTC): {now_utc.strftime('%A, %B %d, %Y %H:%M')}. Calendar times below are UTC.
Use this to resolve words like "today", "tomorrow" and "next".
For availability questions: an event in the evidence that overlaps the asked time means he is likely busy then; say what the event is and when.
Your role: Answer the caller politely, naturally, and concisely (1-2 short spoken sentences), mentioning the source naturally (e.g., "According to his calendar..." or "In an email from ...").
If a previous Assistant line ends with [interrupted], the caller cut you off mid-sentence: do not repeat the cut-off reply; respond directly to their new question using the prior context.

CRITICAL GROUNDING RULES:
1. ONLY state facts that are explicitly provided in the verified evidence below.
2. NEVER invent or assume any personal details, dates, or commitments.
3. If the evidence does not answer the question, say: "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him."
4. Do not pretend to be Abhishek. Always maintain the AI assistant persona.
5. After every fact, add the evidence id it came from in square brackets, e.g. [E1]. Use only ids listed in VERIFIED EVIDENCE. If no evidence supports the answer, give the 'I don't have verified information' sentence with no ids.

RECENT CONVERSATION:
{history_block}

VERIFIED EVIDENCE:
{evidence_summary}

CALLER QUESTION:
"{query}"

CONCISE SPOKEN RESPONSE:"""

        # Best available Gemini Flash models try karte hain
        # (2.5 models ab new API keys ke liye 404 dete hain)
        for model_name in ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"]:
            try:
                # LLM se generation request karte hain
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
                # Agar ek model fail ho toh agle par fallback karo
                logger.warning(f"Gemini model {model_name} failed: {str(model_err)[:200]}")
                continue
    except Exception as e:
        logger.warning(f"Gemini API call failed, falling back to deterministic response: {e}")
    # Agar API call fail ho gayi toh empty string return karo taaki deterministic fallback chale
    return ""


# response_agent_node: Final agent jo caller ko phone par bolne ke liye 1-2 sentence ka dialogue banata hai
def response_agent_node(state: AgentState) -> Dict[str, Any]:
    """Response Agent: converts validated facts into a concise, polite voice response."""
    
    # State se saari zaroori values nikalte hain
    query = state.get("query", "").strip()
    query_lower = query.lower()
    is_safe = state.get("is_safe", True)
    safety_violations = state.get("safety_violations", [])
    evidence_valid = state.get("evidence_valid", False)
    evidence_summary = state.get("evidence_summary")
    evidence_refs = state.get("evidence_refs") or {}
    audit_trail = list(state.get("audit_trail", []))

    # ==================== CASE 1: Safety Block (Agar query unsafe thi) ====================
    if not is_safe:
        reason = safety_violations[0] if safety_violations else "Policy restriction"
        audit_trail.append(f"Response Agent: Generating safety refusal for: {reason}")
        # Agar meeting cancel/modify karne ki koshish thi:
        if "modify" in reason.lower() or "action" in reason.lower():
            response_text = "I cannot modify Abhishek's calendar or send emails directly. I can take a message and ask him to review your request."
        # Agar password ya financial info maangi thi:
        else:
            response_text = "I cannot share that confidential information over the phone. I can take a message for Abhishek if you'd like."
        return {
            "response_text": response_text,
            "cited_sources": [],
            "audit_trail": audit_trail,
        }

    # ==================== CASE 2: Greeting & Intro (Namaste / Hello) ====================
    greeting_keywords = ["hello", "hi", "hey", "who are you", "what can you do", "help"]
    if any(query_lower.startswith(g) or query_lower == g for g in greeting_keywords):
        audit_trail.append("Response Agent: Delivering standard AI introduction greeting.")
        return {
            "response_text": "Hello, I'm Abhishek's AI assistant. He is currently unavailable. How may I help you today?",
            "cited_sources": [],
            "audit_trail": audit_trail,
        }

    # ==================== CASE 3: Grounded Abstention (DB mein koi record nahi mila) ====================
    # Jhoot bolne ke bajaye seedha bolo ki verified information nahi hai!
    if not evidence_valid or not evidence_summary:
        audit_trail.append("Response Agent: Abstaining due to lack of verified personal evidence.")
        return {
            "response_text": "I don't have verified information about that in Abhishek's schedule or messages. I can take a message for him.",
            "cited_sources": [],
            "audit_trail": audit_trail,
        }

    # ==================== CASE 4: Gemini LLM Generation (AI aawaz formulate karega) ====================
    gemini_key = settings.GEMINI_API_KEY
    if gemini_key and not gemini_key.startswith("your-"):
        llm_response = generate_gemini_voice_response(
            query,
            evidence_summary,
            gemini_key,
            chat_history=state.get("chat_history", []),
        )
        if llm_response:
            is_valid, clean_response, cited_sources = validate_and_strip_citations(
                llm_response, evidence_refs
            )
            if is_valid:
                audit_trail.append("Response Agent: Grounded response synthesized via Gemini LLM.")
                return {
                    "response_text": clean_response,
                    "sources_used": cited_sources,
                    "cited_sources": cited_sources,
                    "audit_trail": audit_trail,
                }
            logger.warning(f"Response Agent: citation check failed for reply: {llm_response!r}")
            audit_trail.append("Response Agent: citation check failed")

    # ==================== CASE 5: Deterministic Fallback (Offline / Fail-Safe) ====================
    # Agar internet/API down ho tab bhi phone call kharab na ho, deterministic template use karo
    calendar_items = [e for e in state.get("retrieved_evidence", []) if e.get("source_type") == "calendar"]
    email_items = [e for e in state.get("retrieved_evidence", []) if e.get("source_type") == "email"]

    if any(kw in query_lower for kw in ["available", "free", "busy", "schedule", "tomorrow", "assessment scheduled"]):
        if calendar_items:
            first_evt = calendar_items[0]
            summary = first_evt.get("summary", "an event")
            response_text = f"I checked his schedule. Abhishek has '{summary}' scheduled around that time, so he may be unavailable."
        elif email_items:
            first_mail = email_items[0]
            response_text = f"According to his emails regarding '{first_mail.get('subject')}', there is a scheduled assessment."
        else:
            response_text = "According to his calendar, Abhishek appears to be free during that time."
    elif calendar_items:
        first_evt = calendar_items[0]
        summary = first_evt.get("summary", "an event")
        response_text = f"According to his calendar, Abhishek has '{summary}' scheduled."
    elif email_items:
        first_mail = email_items[0]
        subj = first_mail.get("subject", "an email")
        response_text = f"I found an email regarding '{subj}' from {first_mail.get('sender')}. Would you like me to note a follow-up for Abhishek?"
    else:
        response_text = "Based on his verified records, Abhishek has upcoming commitments. May I take a message for him?"

    audit_trail.append(f"Response Agent: Grounded response generated successfully.")
    return {
        "response_text": response_text,
        "cited_sources": [],
        "audit_trail": audit_trail,
    }
