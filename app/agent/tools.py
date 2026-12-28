import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, asc, desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import CalendarEvent, EmailMessage, ProfileFact, SyncState


async def search_gmail_records(
    session: AsyncSession,
    user_id: int,
    query_terms: List[str],
    category: Optional[str] = None,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    stmt = select(EmailMessage).where(EmailMessage.user_id == user_id)
    if category:
        stmt = stmt.where(EmailMessage.category.ilike(f"%{category}%"))

    term_filters = [
        or_(
            EmailMessage.subject.ilike(f"%{t}%"),
            EmailMessage.body_text.ilike(f"%{t}%"),
            EmailMessage.snippet.ilike(f"%{t}%"),
            EmailMessage.sender_name.ilike(f"%{t}%"),
            EmailMessage.sender_email.ilike(f"%{t}%"),
        )
        for raw in query_terms
        if (t := raw.strip().lower())
    ]
    if term_filters:
        stmt = stmt.where(or_(*term_filters))

    records = (await session.execute(stmt.order_by(desc(EmailMessage.received_at)).limit(limit))).scalars().all()
    return [
        {
            "source_type": "email",
            "id": r.message_id,
            "subject": r.subject,
            "sender": f"{r.sender_name or ''} <{r.sender_email}>".strip(),
            "date": r.received_at.isoformat(),
            "category": r.category,
            "snippet": r.snippet or "",
            "content": (r.body_text or r.snippet or "")[:600],
        }
        for r in records
    ]


async def calendar_coverage(session: AsyncSession, user_id: int) -> Optional[Tuple[datetime.datetime, datetime.datetime]]:
    """Dates the synced calendar is complete for, or None if it never synced.

    Later syncs only fetch changes, so the range stays the one from the first sync.
    """
    stmt = select(SyncState).where(SyncState.user_id == user_id, SyncState.service_name == "calendar")
    state = (await session.execute(stmt)).scalars().first()
    if not state or not state.last_sync_completed_at:
        return None
    first_sync = state.created_at
    if first_sync.tzinfo is None:
        first_sync = first_sync.replace(tzinfo=datetime.timezone.utc)
    settings = get_settings()
    return (
        first_sync - datetime.timedelta(days=settings.CALENDAR_SYNC_DAYS_PAST),
        first_sync + datetime.timedelta(days=settings.CALENDAR_SYNC_DAYS_FUTURE),
    )


async def search_calendar_records(
    session: AsyncSession,
    user_id: int,
    start_time: Optional[datetime.datetime] = None,
    end_time: Optional[datetime.datetime] = None,
    query_terms: Optional[List[str]] = None,
    limit: Optional[int] = 10,
) -> List[Dict[str, Any]]:
    stmt = select(CalendarEvent).where(
        and_(CalendarEvent.user_id == user_id, CalendarEvent.status != "cancelled")
    )
    if start_time and end_time:
        # Overlapping check: event start_time < window end AND event end_time > window start
        stmt = stmt.where(and_(CalendarEvent.start_time < end_time, CalendarEvent.end_time > start_time))
    elif start_time:
        stmt = stmt.where(CalendarEvent.end_time >= start_time)

    if query_terms:
        term_filters = [
            or_(
                CalendarEvent.summary.ilike(f"%{t}%"),
                CalendarEvent.description.ilike(f"%{t}%"),
                CalendarEvent.location.ilike(f"%{t}%"),
            )
            for raw in query_terms
            if (t := raw.strip().lower())
        ]
        if term_filters:
            stmt = stmt.where(or_(*term_filters))

    records = (await session.execute(stmt.order_by(asc(CalendarEvent.start_time)).limit(limit))).scalars().all()
    return [
        {
            "source_type": "calendar",
            "id": r.event_id,
            "summary": r.summary,
            "description": r.description or "",
            "location": r.location or "",
            "start_time": r.start_time.isoformat(),
            "end_time": r.end_time.isoformat(),
            "is_all_day": r.is_all_day,
            "status": r.status,
            "organizer": r.organizer_email,
        }
        for r in records
    ]


async def get_profile_facts(session: AsyncSession) -> List[Dict[str, Any]]:
    records = (await session.execute(select(ProfileFact).order_by(asc(ProfileFact.id)))).scalars().all()
    return [
        {
            "source_type": "profile",
            "id": r.id,
            "section": r.section,
            "title": r.title,
            "names": r.names.splitlines(),
            "tech": r.tech.splitlines(),
            "spoken": r.spoken,
            "details": r.details.splitlines(),
        }
        for r in records
    ]
