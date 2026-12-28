"""Reads and presses the call buttons of Windows Phone Link."""
import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import psutil
import uiautomation as ui

from phone_assistant.windows_audio import OUTPUT, carries_phone_call, devices, sessions

# The library prints a red line, and writes a log file, for every window part it doesn't know. They are harmless.
ui.Logger.Write = staticmethod(lambda *args, **kwargs: None)

PHONE_LINK_PROCESSES = {"phoneexperiencehost.exe", "callingshellapp.exe", "yourphone.exe"}
ACCEPT = re.compile(r"^(accept|answer)\b", re.I)
HANG_UP = re.compile(r"^(end call|hang up|end)\b", re.I)
END_BUTTON_ID = "MiniEndButton"
MAIN_WINDOW_BUTTON_ID = "ConnectivityCardOpenButton"
MAX_DEPTH = 14
INVISIBLE = re.compile(r"[\u200e\u200f\u2066-\u2069\u202a-\u202e]")


@dataclass
class PhoneWindow:
    title: str
    texts: list = field(default_factory=list)
    buttons: list = field(default_factory=list)  # (name, automation id, control)

    @property
    def accept_button(self):
        return next((c for name, _, c in self.buttons if ACCEPT.match(name)), None)

    @property
    def end_button(self):
        return next((c for name, auto_id, c in self.buttons if auto_id == END_BUTTON_ID or HANG_UP.match(name)), None)


def _process_name(pid: int) -> str:
    try:
        return psutil.Process(pid).name().lower()
    except psutil.Error:
        return ""


def _read(window) -> PhoneWindow:
    found = PhoneWindow(title=window.Name or "")
    for control, _ in ui.WalkControl(window, maxDepth=MAX_DEPTH):
        name = INVISIBLE.sub("", control.Name or "").strip()
        kind = control.ControlTypeName
        if kind == "ButtonControl":
            found.buttons.append((name, control.AutomationId, control))
            if control.AutomationId == MAIN_WINDOW_BUTTON_ID:
                break  # Phone Link's main window: calls have their own windows, and reading all of this one takes seconds
        elif kind == "TextControl" and name:
            found.texts.append(name)
    return found


def phone_windows() -> list:
    """Phone Link's own windows, plus Windows notifications that come from Phone Link."""
    result = []
    for window in ui.GetRootControl().GetChildren():
        process = _process_name(window.ProcessId)
        if process in PHONE_LINK_PROCESSES:
            result.append(_read(window))
        elif process.startswith("shell") or (window.Name or "").lower() == "new notification":
            notice = _read(window)
            # Teams, WhatsApp and others also show "Accept" here, so the sender must be Phone Link.
            if any("phone link" in text.lower() for text in [notice.title, *notice.texts, *(b[0] for b in notice.buttons)]):
                result.append(notice)
    return result


def press(button) -> None:
    pattern = button.GetInvokePattern()
    if pattern:
        pattern.Invoke()
    else:
        button.Click(simulateMove=False)


NOT_THE_CALLER = re.compile(r"phone link|incoming|call|mobile|via|accept|decline|notification|^\d{1,2}:\d{2}", re.I)


def caller_name(window: PhoneWindow) -> str:
    # Other notifications, such as Truecaller's, can share the window, so prefer the line above "Incoming Call".
    for above, text in zip(window.texts, window.texts[1:]):
        if text.lower() == "incoming call":
            return above
    texts = [t for t in window.texts if not NOT_THE_CALLER.search(t)]
    return next((t for t in texts if sum(c.isdigit() for c in t) >= 7), texts[0] if texts else "Unknown")


def in_call(windows: list) -> bool:
    """True when Phone Link shows a connected call."""
    return any(w.end_button and not w.accept_button for w in windows)


def phone_sound_is_open() -> bool:
    """True while the phone sends sound to this PC. The phone also does this while it is only ringing."""
    return any(carries_phone_call(s) for d in devices(OUTPUT) for s in sessions(d))


class PhoneControl:
    """Windows ties its accessibility and sound objects to one thread, so all phone work happens on this one."""

    def __init__(self):
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="phone", initializer=self._prepare)

    def _prepare(self):
        self._windows_access = ui.UIAutomationInitializerInThread()

    async def do(self, work, *args):
        return await asyncio.get_running_loop().run_in_executor(self._thread, work, *args)

    async def ringing(self) -> str | None:
        """The caller's name or number while the phone rings, else None."""
        def look():
            window = next((w for w in phone_windows() if w.accept_button), None)
            return caller_name(window) if window else None
        return await self.do(look)

    async def picked_up(self) -> bool:
        return await self.do(lambda: in_call(phone_windows()))

    async def sound_is_open(self) -> bool:
        return await self.do(phone_sound_is_open)

    async def connected(self) -> bool:
        """The sound can stop for a moment when the phone changes from ringing to talking, so look twice."""
        for wait in (1.0, 0):
            if await self.do(lambda: phone_sound_is_open() or in_call(phone_windows())):
                return True
            await asyncio.sleep(wait)
        return False

    async def answer(self) -> None:
        def go():
            window = next((w for w in phone_windows() if w.accept_button), None)
            if window:
                press(window.accept_button)
        await self.do(go)

    async def hang_up(self) -> bool:
        """False when Phone Link shows no End button, so only the caller or the phone can end the call."""
        def go():
            window = next((w for w in phone_windows() if w.end_button), None)
            if window:
                press(window.end_button)
            return window is not None
        return await self.do(go)
