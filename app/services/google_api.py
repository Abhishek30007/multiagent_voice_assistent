import base64
import datetime
import email.utils
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import dateutil.parser
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app.config import logger

EMAIL_CATEGORY_RULES = [
    (r"\b(assessment|exam|test|hackerrank|leetcode|codeforces|quiz|online test|proctor)\b", "Assessment"),
    (r"\b(interview|round|technical round|hr round|discussion|invitation to interview)\b", "Interview"),
    (r"\b(offer letter|internship|job|career|application status|shortlisted|recruiter)\b", "Career"),
    (r"\b(invoice|receipt|billing|bank|payment|statement|credit card|debited)\b", "Finance"),
    (r"\b(security alert|verification code|otp|password reset|verify your email)\b", "Security"),
    (r"\b(meeting|zoom|google meet|teams|agenda|discussion|sync)\b", "Meeting"),
    (r"\b(newsletter|digest|promotion|unsubscribe|weekly update)\b", "Newsletter"),
]


class GmailClient:
    def __init__(self, credentials: Credentials):
        self.service = build("gmail", "v1", credentials=credentials, cache_discovery=False)

    def get_profile(self) -> Dict[str, Any]:
        return self.service.users().getProfile(userId="me").execute()

    def list_message_ids(
        self, query: Optional[str] = None, max_results: int = 100, page_token: Optional[str] = None
    ) -> Tuple[List[str], Optional[str]]:
        params: Dict[str, Any] = {"userId": "me", "maxResults": min(max_results, 500), "includeSpamTrash": False}
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token
        res = self.service.users().messages().list(**params).execute()
        return [m["id"] for m in res.get("messages", []) if "id" in m], res.get("nextPageToken")

    def get_message(self, message_id: str) -> Dict[str, Any]:
        return self.service.users().messages().get(userId="me", id=message_id, format="full").execute()

    def get_history(self, start_history_id: str) -> Tuple[List[str], str]:
        try:
            res = self.service.users().history().list(
                userId="me", startHistoryId=start_history_id, historyTypes=["messageAdded"]
            ).execute()
            added = {
                m["message"]["id"]
                for r in res.get("history", [])
                for m in r.get("messagesAdded", [])
                if m.get("message", {}).get("id")
            }
            return list(added), str(res.get("historyId", start_history_id))
        except Exception as e:
            logger.warning(f"Failed to fetch Gmail history: {e}")
            raise

    @classmethod
    def parse_email_payload(cls, raw: Dict[str, Any]) -> Dict[str, Any]:
        payload = raw.get("payload", {})
        hdr = {h.get("name", "").lower(): h.get("value") for h in payload.get("headers", [])}
        subject = hdr.get("subject") or "(No Subject)"
        from_hdr = hdr.get("from") or ""
        sender_name, sender_email = email.utils.parseaddr(from_hdr)
        sender_email = sender_email or from_hdr or "unknown@domain.com"
        received_at = cls._parse_date(hdr.get("date"), raw.get("internalDate"))
        labels = raw.get("labelIds", [])
        snippet = raw.get("snippet", "")
        body_text, body_html, has_attachments = cls._extract_body(payload)

        if not body_text and body_html:
            clean = re.sub(r"<(style|script).*?</\1>", "", body_html, flags=re.DOTALL | re.IGNORECASE)
            body_text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", clean)).strip()

        return {
            "message_id": raw.get("id"),
            "thread_id": raw.get("threadId"),
            "sender_name": sender_name or None,
            "sender_email": sender_email,
            "recipient": hdr.get("to") or "",
            "cc": hdr.get("cc"),
            "bcc": hdr.get("bcc"),
            "subject": subject,
            "snippet": snippet,
            "body_text": body_text,
            "body_html": body_html,
            "received_at": received_at,
            "labels": ",".join(labels) if labels else None,
            "category": cls._categorize_email(subject, body_text or snippet),
            "is_read": "UNREAD" not in labels,
            "has_attachments": has_attachments,
        }

    @staticmethod
    def _parse_date(date_hdr: Optional[str], internal_ms: Any) -> datetime.datetime:
        if date_hdr:
            try:
                return email.utils.parsedate_to_datetime(date_hdr).astimezone(datetime.timezone.utc)
            except Exception:
                pass
        if internal_ms:
            return datetime.datetime.fromtimestamp(int(internal_ms) / 1000.0, tz=datetime.timezone.utc)
        return datetime.datetime.now(datetime.timezone.utc)

    @staticmethod
    def _extract_body(payload: Dict[str, Any]) -> Tuple[Optional[str], Optional[str], bool]:
        plain, html, has_att = [], [], False

        def walk(part: Dict[str, Any]):
            nonlocal has_att
            if part.get("filename"):
                has_att = True
            data = part.get("body", {}).get("data")
            if data:
                try:
                    decoded = base64.urlsafe_b64decode(data.encode("ASCII")).decode("utf-8", errors="replace")
                    if part.get("mimeType") == "text/plain":
                        plain.append(decoded)
                    elif part.get("mimeType") == "text/html":
                        html.append(decoded)
                except Exception as e:
                    logger.debug(f"MIME decode failed: {e}")
            for sub in part.get("parts", []):
                walk(sub)

        walk(payload)
        return ("\n".join(plain).strip() or None), ("\n".join(html).strip() or None), has_att

    @staticmethod
    def _categorize_email(subject: str, text: str) -> str:
        combined = f"{subject} {text}".lower()
        for pat, cat in EMAIL_CATEGORY_RULES:
            if re.search(pat, combined):
                return cat
        return "General"


class CalendarClient:
    def __init__(self, credentials: Credentials):
        self.service = build("calendar", "v3", credentials=credentials, cache_discovery=False)

    def list_events(
        self,
        calendar_id: str = "primary",
        time_min: Optional[datetime.datetime] = None,
        time_max: Optional[datetime.datetime] = None,
        sync_token: Optional[str] = None,
        page_token: Optional[str] = None,
        max_results: int = 250,
    ) -> Tuple[List[Dict[str, Any]], Optional[str], Optional[str]]:
        params: Dict[str, Any] = {"calendarId": calendar_id, "maxResults": min(max_results, 250), "singleEvents": True}
        if sync_token:
            # Google API rule: syncToken ke saath timeMin/timeMax allow nahi hota
            params["syncToken"] = sync_token
        else:
            params["orderBy"] = "startTime"
            if time_min:
                params["timeMin"] = time_min.isoformat()
            if time_max:
                params["timeMax"] = time_max.isoformat()
        if page_token:
            params["pageToken"] = page_token
        res = self.service.events().list(**params).execute()
        return res.get("items", []), res.get("nextPageToken"), res.get("nextSyncToken")

    @classmethod
    def parse_calendar_event(cls, raw: Dict[str, Any], calendar_id: str = "primary") -> Dict[str, Any]:
        s_dict, e_dict = raw.get("start", {}), raw.get("end", {})
        is_all_day = "dateTime" not in s_dict and "date" in s_dict

        if "dateTime" in s_dict:
            start_time = dateutil.parser.parse(s_dict["dateTime"]).astimezone(datetime.timezone.utc)
        elif "date" in s_dict:
            d = datetime.date.fromisoformat(s_dict["date"])
            start_time = datetime.datetime(d.year, d.month, d.day, tzinfo=datetime.timezone.utc)
        else:
            start_time = datetime.datetime.now(datetime.timezone.utc)

        if "dateTime" in e_dict:
            end_time = dateutil.parser.parse(e_dict["dateTime"]).astimezone(datetime.timezone.utc)
        elif "date" in e_dict:
            d = datetime.date.fromisoformat(e_dict["date"])
            end_time = datetime.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=datetime.timezone.utc)
        else:
            end_time = start_time + datetime.timedelta(hours=1)

        attendees = raw.get("attendees", [])
        return {
            "event_id": raw.get("id", ""),
            "calendar_id": calendar_id,
            "summary": raw.get("summary", "(No Title)"),
            "description": raw.get("description"),
            "location": raw.get("location"),
            "start_time": start_time,
            "end_time": end_time,
            "is_all_day": is_all_day,
            "status": raw.get("status", "confirmed"),
            "organizer_email": raw.get("organizer", {}).get("email"),
            "attendees": json.dumps(
                [{"email": a.get("email"), "displayName": a.get("displayName"), "responseStatus": a.get("responseStatus")} for a in attendees if "email" in a]
            ) if attendees else None,
            "recurrence": json.dumps(raw.get("recurrence")) if raw.get("recurrence") else None,
            "html_link": raw.get("htmlLink"),
        }
