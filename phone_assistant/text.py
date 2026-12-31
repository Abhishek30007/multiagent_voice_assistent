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


# A sentence that stops after one of these words is not finished
GOES_ON = {
    "a", "an", "the", "and", "or", "but", "so", "because", "if", "when", "that", "which", "while", "then", "at", "on", "in", "to", "for", "of", "from",
    "with", "by", "about", "around", "between", "is", "are", "was", "were", "am", "does", "do", "did", "has", "have", "had", "will", "would", "can",
    "could", "should", "his", "her", "my", "your", "our", "their", "i", "i'm", "he's", "it's", "we", "he", "uh", "um", "actually", "abhishek", "know", "whether", "wondering", "wanted", "want",
}
CAN_END_A_QUESTION = {"he", "abhishek", "do", "about", "from", "know", "want"}  # "Where is he?"
QUESTION_DONE, SENTENCE_DONE, NOT_DONE = 0.55, 0.75, 1.0


def pause_that_ends(text: str) -> float:
    """Seconds of silence that mean the caller has finished, judged by how complete their words sound."""
    words = re.findall(r"[a-z0-9']+", text.lower())
    if not words:
        return 0.0
    is_question = text.rstrip().endswith("?")
    if words[-1] in GOES_ON and not (is_question and len(words) > 2 and words[-1] in CAN_END_A_QUESTION):
        return NOT_DONE
    return QUESTION_DONE if is_question else SENTENCE_DONE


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


def first_words_apart(parts: list[str]) -> list[str]:
    """Cuts a long first sentence at a natural pause, so its beginning can be spoken while the rest is prepared."""
    if parts and len(parts[0]) > 50 and (m := re.search(r"(?<=^.{15})[^,:;]*[,:;](?=\s)", parts[0])) and len(parts[0]) - m.end() > 20:
        return [parts[0][: m.end()], parts[0][m.end():].strip(), *parts[1:]]
    return parts
