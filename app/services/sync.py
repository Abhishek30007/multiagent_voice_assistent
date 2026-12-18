import datetime
from typing import Any, Dict, List, Optional, Tuple

from googleapiclient.errors import HttpError
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, logger
from app.db import DistributedSyncLock
from app.models import CalendarEvent, EmailMessage, SyncState, User
from app.services.google_api import CalendarClient, GmailClient
from app.services.google_oauth import GoogleOAuthManager

settings = get_settings()


async def _start_sync_state(session: AsyncSession, user_id: int, service: str) -> SyncState:
    state = (
        await session.execute(select(SyncState).where(SyncState.user_id == user_id, SyncState.service_name == service))
    ).scalars().first()
    if not state:
        state = SyncState(user_id=user_id, service_name=service)
        session.add(state)
    state.sync_status = "running"
    state.last_sync_started_at = datetime.datetime.now(datetime.timezone.utc)
    state.error_message = None
    await session.commit()
    await session.refresh(state)
    return state


class EmailIngestionService:
    @classmethod
    async def sync_emails(
        cls, session: AsyncSession, user: User, max_days: int = 30, force_full_sync: bool = False
    ) -> Tuple[int, str]:
        creds = await GoogleOAuthManager.get_credentials(session, user.id)
        if not creds:
            raise ValueError(f"No active Google OAuth credentials found for user {user.email}")

        gmail = GmailClient(creds)
        state = await _start_sync_state(session, user.id, "gmail")
        total_synced, latest_history_id = 0, None

        try:
            msg_ids: List[str] = []
            incremental = False
            if state.history_id and not force_full_sync:
                try:
                    msg_ids, latest_history_id = gmail.get_history(state.history_id)
                    incremental = True
                except Exception as ex:
                    logger.warning(f"Incremental Gmail sync failed ({ex}); falling back to windowed sync")

            if not incremental:
                cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max_days)).strftime("%Y/%m/%d")
                page_token = None
                while len(msg_ids) < 50:
                    ids, page_token = gmail.list_message_ids(query=f"after:{cutoff}", max_results=settings.GMAIL_MAX_RESULTS_PER_PAGE, page_token=page_token)
                    msg_ids.extend(ids)
                    if not page_token:
                        break
                msg_ids = msg_ids[:50]
                try:
                    latest_history_id = str(gmail.get_profile().get("historyId"))
                except Exception:
                    latest_history_id = None

            for msg_id in msg_ids:
                try:
                    existing = (
                        await session.execute(select(EmailMessage).where(and_(EmailMessage.user_id == user.id, EmailMessage.message_id == msg_id)))
                    ).scalars().first()
                    parsed = GmailClient.parse_email_payload(gmail.get_message(msg_id))
                    if existing:
                        existing.labels, existing.is_read = parsed["labels"], parsed["is_read"]
                    else:
                        session.add(EmailMessage(user_id=user.id, **parsed))
                        total_synced += 1
                        if total_synced % 5 == 0:
                            await session.commit()
                except Exception as err:
                    logger.error(f"Error ingesting email {msg_id}: {err}")

            state.sync_status = "success"
            state.last_sync_completed_at = datetime.datetime.now(datetime.timezone.utc)
            state.items_synced = total_synced
            if latest_history_id:
                state.history_id = latest_history_id
            await session.commit()
            return total_synced, f"Successfully ingested {total_synced} emails"
        except Exception as e:
            state.sync_status, state.error_message = "failed", str(e)
            await session.commit()
            logger.error(f"Gmail sync failed: {e}")
            raise


class CalendarIngestionService:
    @classmethod
    async def sync_calendar(
        cls, session: AsyncSession, user: User, days_past: int = 30, days_future: int = 90, force_full_sync: bool = False
    ) -> Tuple[int, str]:
        creds = await GoogleOAuthManager.get_credentials(session, user.id)
        if not creds:
            raise ValueError(f"No active Google OAuth credentials found for user {user.email}")

        cal = CalendarClient(creds)
        state = await _start_sync_state(session, user.id, "calendar")
        total_synced, new_token = 0, None

        def _fetch_all(t_min, t_max, tok):
            items, page, next_tok = [], None, None
            while True:
                batch, page, sync_tok = cal.list_events("primary", t_min, t_max, tok, page)
                items.extend(batch)
                if sync_tok:
                    next_tok = sync_tok
                if not page:
                    return items, next_tok

        try:
            now = datetime.datetime.now(datetime.timezone.utc)
            t_min, t_max = now - datetime.timedelta(days=days_past), now + datetime.timedelta(days=days_future)
            tok = None if force_full_sync else state.sync_token
            try:
                raw_events, new_token = _fetch_all(None if tok else t_min, None if tok else t_max, tok)
            except HttpError as err:
                if err.resp.status != 410:  # 410 = Google sync token expired
                    raise
                logger.warning("Calendar sync token expired (410). Running full window sync.")
                raw_events, new_token = _fetch_all(t_min, t_max, None)

            for raw in raw_events:
                parsed = CalendarClient.parse_calendar_event(raw, "primary")
                if not parsed["event_id"]:
                    continue
                existing = (
                    await session.execute(select(CalendarEvent).where(and_(CalendarEvent.user_id == user.id, CalendarEvent.event_id == parsed["event_id"])))
                ).scalars().first()
                if existing:
                    for k, v in parsed.items():
                        setattr(existing, k, v)
                else:
                    session.add(CalendarEvent(user_id=user.id, **parsed))
                    total_synced += 1

            state.sync_status = "success"
            state.last_sync_completed_at = datetime.datetime.now(datetime.timezone.utc)
            state.items_synced = len(raw_events)
            if new_token:
                state.sync_token = new_token
            await session.commit()
            return total_synced, f"Successfully processed {len(raw_events)} calendar events ({total_synced} new)"
        except Exception as e:
            state.sync_status, state.error_message = "failed", str(e)
            await session.commit()
            logger.error(f"Calendar sync failed: {e}")
            raise


class SyncManager:
    @classmethod
    async def sync_all_for_user(cls, session: AsyncSession, user: User, force_full: bool = False) -> Dict[str, Any]:
        async with DistributedSyncLock(f"sync:user:{user.id}", timeout_seconds=600) as acquired:
            if not acquired:
                return {"success": False, "message": "A synchronization process is already in progress for this account."}

            results: Dict[str, Any] = {}
            for name, fn in (
                ("gmail", EmailIngestionService.sync_emails),
                ("calendar", CalendarIngestionService.sync_calendar),
            ):
                try:
                    count, msg = await fn(session=session, user=user, force_full_sync=force_full)
                    results[name] = {"success": True, "items_synced": count, "message": msg}
                except Exception as e:
                    logger.error(f"{name} sync failed: {e}")
                    results[name] = {"success": False, "error": str(e)}
            return {"success": True, "services": results}

    @classmethod
    async def get_sync_status(cls, session: AsyncSession, user_id: int) -> Dict[str, Any]:
        states = (await session.execute(select(SyncState).where(SyncState.user_id == user_id))).scalars().all()
        return {
            "is_syncing": any(s.sync_status == "running" for s in states),
            "services": {
                s.service_name: {
                    "service_name": s.service_name,
                    "sync_status": s.sync_status,
                    "items_synced": s.items_synced,
                    "last_sync_started_at": s.last_sync_started_at,
                    "last_sync_completed_at": s.last_sync_completed_at,
                    "error_message": s.error_message,
                }
                for s in states
            },
        }
