import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, asc, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import CalendarEvent, EmailMessage
from app.routes.core import get_or_create_owner_user
from app.schemas import APIResponse, AvailabilityResponse, CalendarEventOut, EmailMessageOut, EmailStatsOut, PaginatedResponse

emails_router = APIRouter()
calendar_router = APIRouter()


# Emails
@emails_router.get("", response_model=PaginatedResponse[EmailMessageOut])
async def list_emails(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    category: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    sender: Optional[str] = Query(None),
    start_date: Optional[datetime.datetime] = Query(None),
    end_date: Optional[datetime.datetime] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    user = await get_or_create_owner_user(db)
    q = select(EmailMessage).where(EmailMessage.user_id == user.id)
    if category:
        q = q.where(func.lower(EmailMessage.category) == category.lower())
    if sender:
        q = q.where(or_(EmailMessage.sender_email.ilike(f"%{sender}%"), EmailMessage.sender_name.ilike(f"%{sender}%")))
    if search:
        q = q.where(
            or_(
                EmailMessage.subject.ilike(f"%{search}%"),
                EmailMessage.snippet.ilike(f"%{search}%"),
                EmailMessage.sender_name.ilike(f"%{search}%"),
                EmailMessage.sender_email.ilike(f"%{search}%"),
            )
        )
    if start_date:
        q = q.where(EmailMessage.received_at >= start_date)
    if end_date:
        q = q.where(EmailMessage.received_at <= end_date)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    emails = (await db.execute(q.order_by(desc(EmailMessage.received_at)).offset((page - 1) * limit).limit(limit))).scalars().all()
    return PaginatedResponse(
        items=[EmailMessageOut.model_validate(e) for e in emails],
        total=total,
        page=page,
        limit=limit,
        total_pages=max((total + limit - 1) // limit, 1),
    )


@emails_router.get("/stats/summary", response_model=APIResponse[EmailStatsOut])
async def get_email_stats(db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    total = (await db.execute(select(func.count(EmailMessage.id)).where(EmailMessage.user_id == user.id))).scalar_one()
    cats = (
        await db.execute(select(EmailMessage.category, func.count(EmailMessage.id)).where(EmailMessage.user_id == user.id).group_by(EmailMessage.category))
    ).all()
    earliest, latest = (
        await db.execute(select(func.min(EmailMessage.received_at), func.max(EmailMessage.received_at)).where(EmailMessage.user_id == user.id))
    ).one()
    return APIResponse(
        success=True,
        data=EmailStatsOut(total_emails=total, categories={c or "Uncategorized": n for c, n in cats}, earliest_email=earliest, latest_email=latest),
    )


@emails_router.get("/{email_id}", response_model=APIResponse[EmailMessageOut])
async def get_email_detail(email_id: int, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    rec = (await db.execute(select(EmailMessage).where(and_(EmailMessage.id == email_id, EmailMessage.user_id == user.id)))).scalars().first()
    if not rec:
        raise HTTPException(status_code=404, detail=f"Email with ID {email_id} not found")
    return APIResponse(success=True, data=EmailMessageOut.model_validate(rec))


# Calendar
@calendar_router.get("/events", response_model=PaginatedResponse[CalendarEventOut])
async def list_calendar_events(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    time_min: Optional[datetime.datetime] = Query(None),
    time_max: Optional[datetime.datetime] = Query(None),
    search: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    user = await get_or_create_owner_user(db)
    q = select(CalendarEvent).where(CalendarEvent.user_id == user.id)
    if time_min:
        q = q.where(CalendarEvent.end_time >= time_min)
    if time_max:
        q = q.where(CalendarEvent.start_time <= time_max)
    if status_filter:
        q = q.where(CalendarEvent.status == status_filter)
    if search:
        q = q.where(
            or_(
                CalendarEvent.summary.ilike(f"%{search}%"),
                CalendarEvent.description.ilike(f"%{search}%"),
                CalendarEvent.location.ilike(f"%{search}%"),
            )
        )

    all_events = (await db.execute(q.order_by(asc(CalendarEvent.start_time)))).scalars().all()
    total = len(all_events)
    start = (page - 1) * limit
    return PaginatedResponse(
        items=[CalendarEventOut.model_validate(e) for e in all_events[start : start + limit]],
        total=total,
        page=page,
        limit=limit,
        total_pages=max((total + limit - 1) // limit, 1),
    )


@calendar_router.get("/availability", response_model=APIResponse[AvailabilityResponse])
async def check_availability(
    start_time: datetime.datetime = Query(...),
    end_time: datetime.datetime = Query(...),
    db: AsyncSession = Depends(get_db),
):
    if end_time <= start_time:
        raise HTTPException(status_code=400, detail="end_time must be strictly after start_time")
    user = await get_or_create_owner_user(db)
    conflicts = (
        await db.execute(
            select(CalendarEvent).where(
                and_(
                    CalendarEvent.user_id == user.id,
                    CalendarEvent.status != "cancelled",
                    CalendarEvent.start_time < end_time,
                    CalendarEvent.end_time > start_time,
                )
            ).order_by(asc(CalendarEvent.start_time))
        )
    ).scalars().all()

    is_available = not conflicts
    return APIResponse(
        success=True,
        message="Available" if is_available else f"Busy with {len(conflicts)} conflicting event(s)",
        data=AvailabilityResponse(
            target_start=start_time,
            target_end=end_time,
            is_available=is_available,
            conflicts=[CalendarEventOut.model_validate(c) for c in conflicts],
        ),
    )


@calendar_router.get("/events/{event_id}", response_model=APIResponse[CalendarEventOut])
async def get_event_detail(event_id: int, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    rec = (await db.execute(select(CalendarEvent).where(and_(CalendarEvent.id == event_id, CalendarEvent.user_id == user.id)))).scalars().first()
    if not rec:
        raise HTTPException(status_code=404, detail=f"Calendar event with ID {event_id} not found")
    return APIResponse(success=True, data=CalendarEventOut.model_validate(rec))
