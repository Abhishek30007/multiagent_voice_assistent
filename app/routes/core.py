import asyncio
import datetime
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, desc, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, logger
from app.db import AsyncSessionLocal, get_db, get_redis_client
from app.models import CallLog, OAuthToken, User
from app.schemas import (
    APIResponse,
    AuthURLResponse,
    CallLogOut,
    ConnectionStatusResponse,
    PaginatedResponse,
    ServiceSyncDetail,
    SyncStatusResponse,
    SyncTriggerResponse,
)
from app.services.google_oauth import GoogleOAuthManager
from app.services.sync import CalendarIngestionService, EmailIngestionService, SyncManager
from app.telemetry import metrics_collector
from app.workers import task_sync_user_data

settings = get_settings()

health_router = APIRouter()
auth_router = APIRouter()
sync_router = APIRouter()
calls_router = APIRouter()
metrics_router = APIRouter()


async def get_or_create_owner_user(db: AsyncSession) -> User:
    user = (await db.execute(select(User).where(User.email == settings.OWNER_EMAIL))).scalars().first()
    if not user:
        user = User(email=settings.OWNER_EMAIL, name=settings.OWNER_NAME, is_active=True, is_owner=True)
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user


# Health
@health_router.get("")
async def health_check(db: AsyncSession = Depends(get_db)):
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    try:
        r = await get_redis_client()
        redis_ok = bool(r and await r.ping())
    except Exception:
        redis_ok = False

    return {
        "status": "healthy" if db_ok else "degraded",
        "app_name": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "components": {
            "database": "connected" if db_ok else "unreachable",
            "redis": "connected" if redis_ok else "unreachable (fallback active)",
        },
    }


# Metrics
@metrics_router.get("/dashboard", response_model=APIResponse[dict])
async def get_dashboard_metrics():
    return APIResponse(success=True, message="Observability metrics retrieved", data=metrics_collector.get_summary())


# Google OAuth
@auth_router.get("/google/url", response_model=APIResponse[AuthURLResponse])
async def get_google_auth_url(state: str | None = Query(None)):
    try:
        url, gen_state = GoogleOAuthManager.get_authorization_url(state=state)
        return APIResponse(success=True, message="Authorization URL generated successfully", data=AuthURLResponse(authorization_url=url, state=gen_state))
    except Exception as e:
        logger.error(f"Google Auth URL error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to generate authorization URL: {e}")


@auth_router.get("/google/callback")
async def google_auth_callback(
    code: str = Query(...),
    state: str | None = Query(None),
    error: str | None = Query(None),
    background_tasks: BackgroundTasks = None,
    db: AsyncSession = Depends(get_db),
):
    if error:
        raise HTTPException(status_code=400, detail=f"Google authorization failed: {error}")
    try:
        token_data = GoogleOAuthManager.exchange_code_for_tokens(code=code, state=state)
        user = await get_or_create_owner_user(db)
        await GoogleOAuthManager.save_or_update_tokens(db, user, token_data)
        if background_tasks:
            background_tasks.add_task(_run_background_sync_all, user.id, True)
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/?tab=settings&connected=true", status_code=status.HTTP_302_FOUND)
    except Exception as e:
        logger.error(f"OAuth callback failed: {e}")
        raise HTTPException(status_code=500, detail=f"Token exchange failed: {e}")


@auth_router.get("/google/status", response_model=APIResponse[ConnectionStatusResponse])
async def check_google_connection_status(db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    rec = (await db.execute(select(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google"))).scalars().first()
    if not rec:
        return APIResponse(
            success=True,
            data=ConnectionStatusResponse(is_connected=False, owner_name=user.name or settings.OWNER_NAME, owner_email=user.email),
        )

    now = datetime.datetime.now(datetime.timezone.utc)
    # SQLite tzinfo drop kar deta hai, stored values UTC hoti hain
    exp = rec.expires_at.replace(tzinfo=datetime.timezone.utc) if rec.expires_at and rec.expires_at.tzinfo is None else rec.expires_at
    scopes = rec.scopes.split(" ") if rec.scopes else []
    return APIResponse(
        success=True,
        data=ConnectionStatusResponse(
            is_connected=True,
            owner_name=user.name or settings.OWNER_NAME,
            owner_email=user.email,
            scopes=scopes,
            expires_at=rec.expires_at,
            is_expired=bool(exp and exp <= now),
            gmail_connected=any("gmail" in s for s in scopes),
            calendar_connected=any("calendar" in s for s in scopes),
        ),
    )


@auth_router.post("/google/disconnect", response_model=APIResponse[dict])
async def disconnect_google_account(db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    await db.execute(delete(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google"))
    await db.commit()
    return APIResponse(success=True, message="Google account disconnected successfully. Tokens deleted.", data={"user_id": user.id, "email": user.email})


# Sync
async def _run_background_sync(user_id: int, service: str, force_full: bool) -> None:
    async with AsyncSessionLocal() as session:
        user = (await session.execute(select(User).where(User.id == user_id))).scalars().first()
        if not user:
            return
        try:
            if service == "all":
                await SyncManager.sync_all_for_user(session, user, force_full=force_full)
            elif service == "gmail":
                await EmailIngestionService.sync_emails(session, user, force_full_sync=force_full)
            elif service == "calendar":
                await CalendarIngestionService.sync_calendar(session, user, force_full_sync=force_full)
        except Exception as e:
            logger.error(f"Background {service} sync failed: {e}")


async def _run_background_sync_all(user_id: int, force_full: bool) -> None:
    await _run_background_sync(user_id, "all", force_full)


@sync_router.post("/all", response_model=APIResponse[SyncTriggerResponse])
async def trigger_sync_all(background_tasks: BackgroundTasks, force_full: bool = Query(False), db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    background_tasks.add_task(_run_background_sync_all, user.id, force_full)
    return APIResponse(success=True, message="Background synchronization started for Gmail and Calendar", data=SyncTriggerResponse(task_id=f"sync_all_{user.id}", status="queued", message="Data ingestion pipeline initiated"))


@sync_router.post("/gmail", response_model=APIResponse[SyncTriggerResponse])
async def trigger_sync_gmail(background_tasks: BackgroundTasks, force_full: bool = Query(False), db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    background_tasks.add_task(_run_background_sync, user.id, "gmail", force_full)
    return APIResponse(success=True, message="Background synchronization started for Gmail", data=SyncTriggerResponse(task_id=f"sync_gmail_{user.id}", status="queued", message="Gmail ingestion initiated"))


@sync_router.post("/calendar", response_model=APIResponse[SyncTriggerResponse])
async def trigger_sync_calendar(background_tasks: BackgroundTasks, force_full: bool = Query(False), db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    background_tasks.add_task(_run_background_sync, user.id, "calendar", force_full)
    return APIResponse(success=True, message="Background synchronization started for Google Calendar", data=SyncTriggerResponse(task_id=f"sync_calendar_{user.id}", status="queued", message="Calendar ingestion initiated"))


@sync_router.post("/incoming_call", response_model=APIResponse[SyncTriggerResponse])
async def sync_for_incoming_call(db: AsyncSession = Depends(get_db)):
    """Fetches the latest emails and events while the phone rings.

    Runs in the Celery worker, because Google's client blocks and would hold up the answers of the call if it ran here.
    """
    user = await get_or_create_owner_user(db)
    try:
        # A sync that could not start within a minute is of no use to this call.
        task = await asyncio.to_thread(task_sync_user_data.apply_async, kwargs={"user_id": user.id}, expires=60, retry=False)
    except Exception as e:
        logger.error(f"Could not start the sync for an incoming call: {e}")
        raise HTTPException(status_code=503, detail="The sync could not be started")
    return APIResponse(success=True, message="Synchronization started for the incoming call", data=SyncTriggerResponse(task_id=task.id, status="queued", message="Gmail and Calendar are being updated"))


@sync_router.get("/status", response_model=APIResponse[SyncStatusResponse])
async def get_sync_status(db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    s = await SyncManager.get_sync_status(db, user.id)
    return APIResponse(
        success=True,
        data=SyncStatusResponse(
            is_syncing=s.get("is_syncing", False),
            services={k: ServiceSyncDetail(**v) for k, v in s.get("services", {}).items()},
        ),
    )


# Call History
@calls_router.get("/history", response_model=PaginatedResponse[CallLogOut])
async def list_call_history(page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    total = (await db.execute(select(func.count(CallLog.id)).where(CallLog.user_id == user.id))).scalar_one()
    rows = (
        await db.execute(select(CallLog).where(CallLog.user_id == user.id).order_by(desc(CallLog.call_start_time)).offset((page - 1) * limit).limit(limit))
    ).scalars().all()

    items = []
    for c in rows:
        try:
            sources = json.loads(c.evidence_source_references) if c.evidence_source_references else []
        except Exception:
            sources = []
        items.append(
            CallLogOut(
                id=c.id,
                call_id=c.call_id,
                caller_number=c.caller_number,
                call_start_time=c.call_start_time.isoformat(),
                duration_seconds=c.duration_seconds,
                call_status=c.call_status,
                turn_count=c.turn_count,
                agent_execution_summary=c.agent_execution_summary,
                evidence_sources=sources,
            )
        )
    return PaginatedResponse(items=items, total=total, page=page, limit=limit, total_pages=max((total + limit - 1) // limit, 1))
