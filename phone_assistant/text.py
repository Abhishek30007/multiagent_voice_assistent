"""Small fixes to text on its way in and out of speech."""
import re

CALLER_IS_LEAVING = re.compile(r"\b(good\s?bye|bye|bye bye|that's all|that is all|nothing else)\b", re.I)
HANG_UP = re.compile(
    r"\b(hang up|(end|cut|disconnect|drop|close|finish) (the|this) (call|phone)|(cut|disconnect) it|you can (disconnect|cut))\b", re.I)
NOT_HANG_UP = re.compile(r"\b(don't|do not|didn't|did not|why|never|before)\b", re.I)
NO_MORE = re.compile(r"^\W*(no|nope|nah)\b[\s,.]*(no|thanks|thank you|that's it|that is it|so much|very much|[\s,.!])*$", re.I)


def is_goodbye(text: str, last_said: str = "") -> bool:
    words = len(text.split())
    if NO_MORE.match(text) and "anything else" in last_said:
        return True
    if words <= 14 and HANG_UP.search(text) and not NOT_HANG_UP.search(text):
        return True
    return words <= 8 and bool(CALLER_IS_LEAVING.search(text))


def tidy_transcript(text: str) -> str:
    """The recognizer writes "5.30 p.m."; the calendar agent reads "5:30 pm"."""
    text = re.sub(r"\b(\d{1,2})\.(\d{2})(?=\s*[ap]\.?\s?m\b)", r"\1:\2", text, flags=re.I)
    return re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", text, flags=re.I).strip()


def speakable(text: str) -> str:
    """ "04:00 PM" is read out as "oh four"; "4 PM" sounds natural."""
    text = re.sub(r"\s*<[^<>\s]+@[^<>\s]+>", "", text)  # nobody wants an email address spelled out
    text = re.sub(r"\b0?(\d{1,2}):00\s*([AP]M)\b", r"\1 \2", text)
    return re.sub(r"\b0(\d:\d{2}\s*[AP]M)\b", r"\1", text)


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[\"'A-Z])", text.strip()) if s]
