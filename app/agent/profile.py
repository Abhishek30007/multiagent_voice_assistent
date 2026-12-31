"""Finds the resume and portfolio facts that answer a caller, and a short spoken answer from them."""
import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

NOT_IN_PROFILE = "I don't have verified information about that in Abhishek's resume or portfolio. I can take a message for him."

# These belong to the calendar or the emails, even when a project is mentioned
NOT_ABOUT_PROFILE = re.compile(
    r"\b(e-?mails?|mails?|inbox|messages?|free|busy|available|unavailable|availability|calendar|schedule[ds]?|meetings?|appointments?|"
    r"interviews?|assessments?|invit\w+|offer(?:s|ed)?|letters?|feedback|last date|(?:which|what) date|(?:coding|online) tests?|due|submit\w*|reply|sent|send|receive[ds]?|today|tomorrow|tonight|yesterday|(?:mon|tues|wednes|thurs|fri|satur|sun)day|deadline|\d+ ?[ap]\.?m)\b",
    re.IGNORECASE,
)
ABOUT_THE_CALLER = re.compile(r"\b(i'?m|i am|we'?re|we are|this is|my name|we have|i have|calling)\b", re.IGNORECASE)
ASKS = re.compile(r"\?|\b(what|which|where|how|who|why|tell me|does|did|has he|is he|can you|could you|know)\b", re.IGNORECASE)

SECTION_WORDS = {
    "project": r"projects?|portfolio|working on|(?:he|abhishek) (?:has |have )?(?:built|build|made|make|developed|develop|created|create)",
    "skills": r"skills?|skill ?sets?|tech|tech ?stacks?|technolog(?:y|ies)|technical|programming|coding|languages?|frameworks?|expertise|good at\W*$|(?:web|app|software) development|back ?end|front ?end|full ?stack",
    "experience": r"experienced?|internships?|interned|intern|worked|work history|work for|company|companies|employer|where (?:did|does|has) (?:he|abhishek) work",
    "education": r"education|educational|college|university|degree|study|studies|studying|studied|student|graduat\w+|school|branch|b\.? ?tech|c\.? ?g\.? ?p\.? ?a|gpa|marks|grades?|qualifications?|which year|what year",
    "achievement": r"achievements?|achieved|awards?|won|win|prizes?|hackathons?|leadership|accomplish\w*|competitive|dsa|problem solving|solved?|strengths?|clubs?",
    "about": r"about (?:him|himself|yourself|you|abhishek(?: kumar)?)(?!['\w])|introduc\w+|background|resume|cv|profile|what does (?:he|abhishek) do|where (?:is|does) (?:he|abhishek) (?:from|live|based)",
}
SECTION_PATTERNS = {name: re.compile(rf"\b(?:{words})(?!\w)", re.IGNORECASE) for name, words in SECTION_WORDS.items()}

ASKS_TECH = re.compile(r"\b(what (?:did|does|has) (?:he|it) use[ds]?|use[ds]? (?:to (?:build|make|create)|for|in)|tech\w*|stacks?|tools?|frameworks?|languages?|librar\w+|built (?:with|using|in|on)|made (?:with|using)|databases?)\b", re.IGNORECASE)
ASKS_MORE = re.compile(r"\b(more|details?|detailed|elaborate|what else|anything else|explain|in depth)\b", re.IGNORECASE)
NEEDS_THOUGHT = re.compile(r"\b(how|why|challenges?|difficult\w*|hardest|best|favou?rite|compare|difference|role|results?|accura\w+|when|proud)\b", re.IGNORECASE)
FOLLOW_UP = re.compile(r"\b(it|that|this|one|he use[ds]?|did he|his role|there|more|details?|explain|elaborate|what else|project|next)\b", re.IGNORECASE)
ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4, "sixth": 5, "6th": 5}
ASKS_ONE_SKILL = re.compile(
    r"\b(?:he|abhishek) (?:know|knows|(?:work|worked) (?:with|in|on)|use|used|(?:familiar|comfortable) with|good (?:at|in|with)|(?:have |has |any )*(?:experience|worked) (?:with|in|of)|code in) "
    r"(?!about\b|that\b|this\b|my\b|the\b|me\b|you\b|how\b|if\b|when\b|what\b|who\b|it\b|him\b|any\b|a\b|his\b|i\b|we\b|in\b)[\w+#./-]+(?: [\w+#./-]+){0,2}\W*$",
    re.IGNORECASE,
)
# What callers say, or what the recognizer writes, for a skill
SKILL_ALIASES = {
    "ai": "generativeai", "genai": "generativeai", "artificialintelligence": "generativeai", "llm": "llms", "largelanguagemodels": "llms",
    "gemini": "geminiapi", "cplusplus": "c++", "cpp": "c++", "postgres": "postgresql", "mongo": "mongodb", "googlecloud": "gcp", "bedrock": "amazonbedrock",
    "restapi": "restapis", "websocket": "websockets", "vectordatabase": "vectordatabases", "vectordb": "vectordatabases", "tailwind": "tailwindcss",
    "html": "html5", "css": "css3", "redux": "reduxtoolkit", "dsa": "datastructuresandalgorithms", "datastructures": "datastructuresandalgorithms",
    "algorithms": "datastructuresandalgorithms", "oop": "objectorientedprogramming", "oops": "objectorientedprogramming", "oauth": "oauth20",
    "naturallanguageprocessing": "nlp", "github": "git", "react": "reactjs", "node": "nodejs", "expressjs": "expressjs", "typescript": "typescript",
    "strands": "awsstrandsagents", "multiagent": "multiagentsystems", "multiagents": "multiagentsystems", "testing": "unittesting",
}


@dataclass
class ProfileAnswer:
    text: str
    facts: List[Dict[str, Any]] = field(default_factory=list)
    certain: bool = True  # False when only a general word such as "internship" pointed here
    named: bool = False  # the caller said the name of a project, job or skill
    complete: bool = True  # False when Gemini could word a better answer from the facts


def _joined(text: str) -> str:
    return re.sub(r"[^a-z0-9+#]", "", text.lower())


def _phrases(text: str, longest: int = 4) -> List[str]:
    """Every run of up to four words, written together: "fast api" also matches FastAPI."""
    words = [w for w in (_joined(w) for w in re.split(r"[\s,?!/-]+", text)) if w]
    return ["".join(words[i:i + n]) for n in range(1, longest + 1) for i in range(len(words) - n + 1)]


def _and(items: List[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _named(query: str, facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Facts the caller named, allowing for small mistakes of the recognizer."""
    phrases = [p for p in _phrases(query) if len(p) >= 3]

    def said(fact) -> bool:
        if fact["section"] in ("about", "skills"):
            return False
        for name in map(_joined, [fact["title"], *fact["names"]]):
            if any(p == name or (len(name) >= 7 and p[0] == name[0] and difflib.SequenceMatcher(None, p, name).ratio() >= 0.84) for p in phrases):
                return True
        return False
    return [f for f in facts if said(f)]


def _skill_asked(query: str, facts: List[Dict[str, Any]]) -> Optional[str]:
    known = {_joined(t): t for f in facts for t in f["tech"]}
    for phrase in sorted(_phrases(query), key=len, reverse=True):
        if skill := known.get(SKILL_ALIASES.get(phrase, phrase)):
            return skill
    return None


def _talked_about(replies: List[str], facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Projects and jobs in the newest reply that named any."""
    for reply in replies:
        if found := [f for f in facts if f["section"] in ("project", "experience") and f["title"].lower() in reply.lower()]:
            return found
    return []


def _about_one(query: str, fact: Dict[str, Any], replies: List[str]) -> ProfileAnswer:
    if ASKS_TECH.search(query) and fact["tech"]:
        return ProfileAnswer(f"For {fact['title']}, Abhishek used {_and(fact['tech'][:7])}.", [fact], named=True)
    just_said = bool(replies) and fact["spoken"] in replies[0]
    text = fact["spoken"]
    if fact["details"] and (just_said or ASKS_MORE.search(query) or re.search(r"\b(?:how(?! long)|many)\b", query, re.IGNORECASE)):
        unsaid = [d for d in fact["details"] if not any(d in r for r in replies)]
        if unsaid:
            told = any(fact["spoken"] in r for r in replies) or not ASKS_MORE.search(query)
            text = " ".join(unsaid[:2] if told else [fact["spoken"], unsaid[0]])  # "Explain X" starts with what X is
        elif ASKS_MORE.search(query):
            text = f"That is all I know about {fact['title']}. I can take a message for Abhishek if you'd like to hear more."
    return ProfileAnswer(text, [fact], named=True, complete=not NEEDS_THOUGHT.search(query))


def answer_from_profile(query: str, replies: List[str], facts: List[Dict[str, Any]]) -> Optional[ProfileAnswer]:
    """`replies` are the assistant's earlier replies, newest first. None if the question is not about the profile."""
    if not facts or NOT_ABOUT_PROFILE.search(query) or (ABOUT_THE_CALLER.search(query) and not ASKS.search(query)):
        return None

    if named := _named(query, facts):
        if len(named) == 1:
            return _about_one(query, named[0], replies)
        return ProfileAnswer(" ".join(f["spoken"] for f in named[:2]), named, named=True, complete=False)

    projects = [f for f in facts if f["section"] == "project"]
    at_work = [f for f in facts if f["section"] == "experience" and f["tech"]]  # projects built in a job
    all_projects = projects + at_work
    recent = _talked_about(replies[:3], facts)
    if recent:
        ordinal = next((n for word, n in ORDINALS.items() if re.search(rf"\b{word}\b", query, re.IGNORECASE)), None)
        if re.search(r"\blast (?:one|project)\b", query, re.IGNORECASE):
            ordinal = len(all_projects) - 1
        elif re.search(r"\b(?:next|another|other) (?:one|project)\b", query, re.IGNORECASE) and recent[-1] in all_projects:
            ordinal = (all_projects.index(recent[-1]) + 1) % len(all_projects)
        if ordinal is not None and ordinal < len(all_projects):
            return _about_one(query, all_projects[ordinal], replies)

    skill = _skill_asked(query, facts)
    sections = [name for name, pattern in SECTION_PATTERNS.items() if pattern.search(query)]

    # "What did he use for it?" right after hearing about one project
    if len(recent) == 1 and not skill and FOLLOW_UP.search(query) and (ASKS_TECH.search(query) or ASKS_MORE.search(query) or NEEDS_THOUGHT.search(query)) and not re.search(r"\bprojects\b", query):
        return _about_one(query, recent[0], replies)

    if skill and (sections or ASKS.search(query)):
        used_in = [f for f in facts if f["section"] in ("project", "experience") and skill in f["tech"]]
        text = f"Yes, Abhishek knows {skill}."
        if used_in:
            text += f" He used it in {_and([f['title'] for f in used_in[:3]])}."
        return ProfileAnswer(text, used_in or [f for f in facts if f["section"] == "skills"], named=True, complete=not NEEDS_THOUGHT.search(query))
    if ASKS_ONE_SKILL.search(query) and sections in ([], ["experience"]):
        return ProfileAnswer(NOT_IN_PROFILE)

    if not sections:
        return None
    if "about" in sections and len(sections) > 1:
        sections.remove("about")
    if "project" in sections and "experience" in sections and not re.search(r"\b(?:intern\w*|experienced?|compan\w+)\b", query, re.IGNORECASE):
        sections.remove("experience")  # "What projects has he worked on?"
    if "project" in sections and re.search(r"\bintern\w*\b", query, re.IGNORECASE) and not re.search(r"\bprojects?\b", query, re.IGNORECASE):
        sections.remove("project")  # "What did he build during his internship?"
    if "project" in sections and "skills" in sections:
        sections.remove("project" if ASKS_TECH.search(query) else "skills")
    found = [f for f in facts if f["section"] in sections]
    if not found:
        return None
    if sections == ["project"]:
        text = projects[0]["spoken"]
        if len(projects) > 1:
            text = f"Abhishek has built {len(projects)} main projects: {_and([p['title'] for p in projects])}."
            text += f" He also worked on {_and([w['title'] for w in at_work])} in his internship." if at_work else ""
            text += " Which one would you like to hear about?"
        return ProfileAnswer(text, all_projects, complete=not NEEDS_THOUGHT.search(query))
    if len(sections) == 1:
        text = " ".join(f["spoken"] for f in found[:2])
        if ASKS_MORE.search(query):
            text = " ".join([d for f in found for d in f["details"] if not any(d in r for r in replies)][:2]) or text
        return ProfileAnswer(text, found, certain=False, complete=not NEEDS_THOUGHT.search(query))
    firsts = [next(f for f in found if f["section"] == s) for s in sections if any(f["section"] == s for f in found)]
    return ProfileAnswer(" ".join(f["spoken"] for f in firsts[:2]), found, certain=False, complete=False)
