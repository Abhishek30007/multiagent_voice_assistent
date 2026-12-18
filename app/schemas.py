from datetime import datetime
from typing import Dict, Generic, List, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class APIResponse(BaseModel, Generic[T]):
    success: bool = True
    message: str = "Operation completed successfully"
    data: Optional[T] = None


class PaginatedResponse(BaseModel, Generic[T]):
    items: List[T]
    total: int
    page: int
    limit: int
    total_pages: int


# Auth
class AuthURLResponse(BaseModel):
    authorization_url: str
    state: str


class ConnectionStatusResponse(BaseModel):
    is_connected: bool
    owner_name: str
    owner_email: str
    provider: str = "google"
    scopes: List[str] = []
    expires_at: Optional[datetime] = None
    is_expired: bool = False
    gmail_connected: bool = False
    calendar_connected: bool = False


# Emails
class EmailMessageOut(BaseModel):
    id: int
    message_id: str
    thread_id: Optional[str] = None
    sender_name: Optional[str] = None
    sender_email: str
    recipient: Optional[str] = None
    subject: Optional[str] = None
    snippet: Optional[str] = None
    body_text: Optional[str] = None
    received_at: datetime
    category: Optional[str] = None
    is_read: bool = False
    has_attachments: bool = False
    created_at: datetime
    model_config = {"from_attributes": True}


class EmailStatsOut(BaseModel):
    total_emails: int
    categories: Dict[str, int]
    earliest_email: Optional[datetime] = None
    latest_email: Optional[datetime] = None


# Calendar
class CalendarEventOut(BaseModel):
    id: int
    event_id: str
    calendar_id: str
    summary: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None
    start_time: datetime
    end_time: datetime
    is_all_day: bool
    status: str
    organizer_email: Optional[str] = None
    attendees: Optional[str] = None
    html_link: Optional[str] = None
    created_at: datetime
    model_config = {"from_attributes": True}


class AvailabilityResponse(BaseModel):
    target_start: datetime
    target_end: datetime
    is_available: bool
    conflicts: List[CalendarEventOut] = []


# Sync
class ServiceSyncDetail(BaseModel):
    service_name: str
    sync_status: str
    items_synced: int
    last_sync_started_at: Optional[datetime] = None
    last_sync_completed_at: Optional[datetime] = None
    error_message: Optional[str] = None


class SyncStatusResponse(BaseModel):
    is_syncing: bool
    services: Dict[str, ServiceSyncDetail]


class SyncTriggerResponse(BaseModel):
    task_id: Optional[str] = None
    status: str
    message: str


# Agent & Calls
class AgentQueryRequest(BaseModel):
    query: str = Field(..., description="Spoken or text question from caller")
    caller_phone: Optional[str] = None
    call_id: Optional[str] = None
    chat_history: Optional[List[Dict[str, str]]] = Field(default_factory=list)


class AgentQueryResponse(BaseModel):
    query: str
    response_text: str
    is_safe: bool
    evidence_valid: bool
    sources_used: List[Dict[str, str]] = []
    cited_sources: List[Dict[str, str]] = []
    audit_trail: List[str] = []


class CallLogOut(BaseModel):
    id: int
    call_id: str
    caller_number: str
    call_start_time: str
    duration_seconds: int
    call_status: str
    turn_count: int
    agent_execution_summary: Optional[str] = None
    evidence_sources: List[dict] = []
