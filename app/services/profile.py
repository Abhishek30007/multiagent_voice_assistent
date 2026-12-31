"""Resume and portfolio facts: read from profile/profile.json into the database when the backend starts."""
import json
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import logger
from app.models import ProfileFact

PROFILE_FILE = Path(__file__).resolve().parents[2] / "profile" / "profile.json"
SECTIONS = ("about", "education", "experience", "project", "skills", "achievement")
COLUMNS = ("section", "title", "names", "tech", "spoken", "details")


def read_profile(path: Path = PROFILE_FILE) -> list[dict[str, str]]:
    rows = []
    for fact in json.loads(path.read_text(encoding="utf-8"))["facts"]:
        if fact["section"] not in SECTIONS:
            raise ValueError(f"Unknown section {fact['section']!r}. Use one of: {', '.join(SECTIONS)}")
        rows.append({
            "section": fact["section"],
            "title": fact["title"],
            "names": "\n".join(fact.get("names", [])),
            "tech": "\n".join(fact.get("tech", [])),
            "spoken": fact["spoken"],
            "details": "\n".join(fact.get("details", [])),
        })
    return rows


async def load_profile(session: AsyncSession, path: Path = PROFILE_FILE) -> int:
    """Makes the table match the file. Returns the number of facts, or 0 if there is no file."""
    if not path.exists():
        logger.info(f"No resume and portfolio facts: {path} does not exist.")
        return 0
    rows = read_profile(path)
    stored = (await session.execute(select(ProfileFact).order_by(ProfileFact.id))).scalars().all()
    if [{c: getattr(f, c) for c in COLUMNS} for f in stored] != rows:
        await session.execute(delete(ProfileFact))
        for row in rows:
            session.add(ProfileFact(**row))
            await session.flush()  # one by one, so that the ids keep the order of the file
        await session.commit()
        logger.info(f"Stored {len(rows)} resume and portfolio facts.")
    return len(rows)
