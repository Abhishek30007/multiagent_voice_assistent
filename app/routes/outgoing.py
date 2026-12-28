"""Calls that the owner starts from the dashboard.

The backend runs in Docker and can't use Phone Link, so it only holds the request. `phone_assistant` on the laptop asks for it
every second, dials, and reports back. There is one phone, so there is one call at a time, kept in memory.
"""
import re
import time
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, field_validator

LAPTOP_ONLINE_FOR = 6  # seconds since the assistant last asked for work
TAKEN_WITHIN = 10  # an older request is dropped, so the phone never dials by surprise
LAPTOP_HOSTS = {"localhost", "127.0.0.1"}


def on_this_laptop(request: Request, x_laptop: Optional[str] = Header(None)) -> None:
    """Only the dashboard opened on this laptop may use the phone.

    The public demo link arrives with its own host name, and another website can't send the extra header.
    """
    if request.url.hostname not in LAPTOP_HOSTS or not x_laptop:
        raise HTTPException(status_code=403, detail="Calls can only be placed from the dashboard on the laptop")


router = APIRouter(dependencies=[Depends(on_this_laptop)])


class PlaceCallRequest(BaseModel):
    number: str

    @field_validator("number")
    @classmethod
    def full_phone_number(cls, value: str) -> str:
        number = re.sub(r"[\s().-]", "", value)
        # Short numbers (emergency, service) and codes with * or # are never dialled.
        if not re.fullmatch(r"\+?[0-9]{10,15}", number):
            raise ValueError("Enter a full phone number, 10 to 15 digits")
        return number


class LaptopState(BaseModel):
    busy: bool = False


class CallUpdate(BaseModel):
    status: Optional[Literal["dialling", "ringing", "talking", "ended"]] = None
    detail: Optional[str] = None
    line: Optional[str] = None


class OutgoingCall(BaseModel):
    id: str
    number: str
    status: str = "requested"
    detail: str = ""
    lines: list[str] = []


class Desk:
    def __init__(self) -> None:
        self.call: Optional[OutgoingCall] = None
        self.requested_at = 0.0
        self.cancelled = False
        self.laptop_seen = float("-inf")
        self.laptop_busy = False

    @property
    def laptop_online(self) -> bool:
        return time.monotonic() - self.laptop_seen < LAPTOP_ONLINE_FOR

    def end(self, detail: str) -> None:
        self.call.status, self.call.detail = "ended", detail

    def refresh(self) -> None:
        """Ends a call that nobody is working on any more."""
        if not self.call or self.call.status == "ended":
            return
        if self.call.status == "requested":
            if time.monotonic() - self.requested_at > TAKEN_WITHIN:
                self.end("The assistant on the laptop did not take the call")
        elif not self.laptop_online:
            self.end("The assistant on the laptop stopped")


desk = Desk()


def _view() -> dict:
    desk.refresh()
    return {"assistant_online": desk.laptop_online, "assistant_busy": desk.laptop_busy, "call": desk.call}


@router.get("")
async def outgoing_state():
    return _view()


@router.post("")
async def place_call(payload: PlaceCallRequest):
    desk.refresh()
    if not desk.laptop_online:
        raise HTTPException(status_code=503, detail="The assistant is not running on the laptop. Start it with: python -m phone_assistant")
    if desk.laptop_busy or (desk.call and desk.call.status != "ended"):
        raise HTTPException(status_code=409, detail="The phone is busy with another call")
    desk.call = OutgoingCall(id=uuid.uuid4().hex[:12], number=payload.number)
    desk.requested_at, desk.cancelled = time.monotonic(), False
    return _view()


@router.post("/hang_up")
async def hang_up():
    if desk.call and desk.call.status == "requested":
        desk.end("Cancelled")
    desk.cancelled = True
    return _view()


# Used by phone_assistant

@router.post("/next")
async def next_call(laptop: LaptopState):
    """The assistant asks this every second. It hands over a waiting call once."""
    desk.refresh()
    desk.laptop_seen, desk.laptop_busy = time.monotonic(), laptop.busy
    waiting = None
    if not laptop.busy and desk.call and desk.call.status == "requested":
        desk.call.status = "dialling"
        waiting = {"id": desk.call.id, "number": desk.call.number}
    return {"call": waiting, "hang_up": desk.cancelled}


@router.post("/{call_id}/update")
async def update_call(call_id: str, update: CallUpdate):
    if not desk.call or desk.call.id != call_id:
        raise HTTPException(status_code=404, detail="Unknown call")
    if update.status:
        desk.call.status, desk.call.detail = update.status, update.detail or ""
    elif update.detail is not None:
        desk.call.detail = update.detail
    if update.line:
        desk.call.lines.append(update.line)
    return {"ok": True}
