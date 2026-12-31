import datetime
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CalendarEvent, EmailMessage, User


@pytest.mark.asyncio
async def test_health_endpoint(client: AsyncClient):
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert data["components"]["database"] == "connected"


@pytest.mark.asyncio
async def test_email_endpoints(client: AsyncClient, db_session: AsyncSession, test_owner: User):
    # Seed sample emails
    now = datetime.datetime.now(datetime.timezone.utc)
    email1 = EmailMessage(
        user_id=test_owner.id,
        message_id="msg_001",
        thread_id="th_001",
        sender_name="Tech Recruiter",
        sender_email="recruiter@techcorp.com",
        subject="Invitation to Online Assessment - SDE",
        snippet="Please complete your test by tomorrow",
        body_text="Your assessment is tomorrow at 4 PM.",
        received_at=now,
        category="Assessment",
        is_read=False,
    )
    email2 = EmailMessage(
        user_id=test_owner.id,
        message_id="msg_002",
        thread_id="th_002",
        sender_name="HDFC Bank",
        sender_email="alerts@hdfcbank.net",
        subject="Monthly Account Statement",
        snippet="Your statement is ready",
        body_text="Please find your statement attached.",
        received_at=now - datetime.timedelta(days=2),
        category="Finance",
        is_read=True,
    )
    db_session.add_all([email1, email2])
    await db_session.commit()

    # 1. List emails
    res = await client.get("/api/v1/emails")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 2
    assert len(data["items"]) == 2

    # 2. Filter by category
    res_cat = await client.get("/api/v1/emails?category=Assessment")
    assert res_cat.status_code == 200
    data_cat = res_cat.json()
    assert data_cat["total"] == 1
    assert data_cat["items"][0]["message_id"] == "msg_001"

    # 3. Search keyword
    res_search = await client.get("/api/v1/emails?search=statement")
    assert res_search.status_code == 200
    data_search = res_search.json()
    assert data_search["total"] == 1
    assert data_search["items"][0]["message_id"] == "msg_002"


@pytest.mark.asyncio
async def test_calendar_events_endpoint(client: AsyncClient, db_session: AsyncSession, test_owner: User):
    now = datetime.datetime.now(datetime.timezone.utc)
    tomorrow = (now + datetime.timedelta(days=1)).replace(hour=16, minute=0, second=0, microsecond=0)
    tomorrow_end = tomorrow + datetime.timedelta(hours=1)

    event = CalendarEvent(
        user_id=test_owner.id,
        event_id="cal_evt_999",
        summary="Online Assessment Scheduled",
        description="Coding round on platform",
        start_time=tomorrow,
        end_time=tomorrow_end,
        status="confirmed",
    )
    db_session.add(event)
    await db_session.commit()

    res = await client.get("/api/v1/calendar/events")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert data["items"][0]["event_id"] == "cal_evt_999"
