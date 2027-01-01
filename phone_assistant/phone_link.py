"""Notices, answers and ends calls: through Windows itself, and through the buttons of Windows Phone Link."""
import asyncio
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import psutil
import uiautomation as ui
from comtypes import COMError

from phone_assistant.windows_audio import OUTPUT, carries_phone_call, devices, sessions
from phone_assistant.windows_calls import WindowsCalls

# The library prints a red line, and writes a log file, for every window part it doesn't know. They are harmless.
ui.Logger.Write = staticmethod(lambda *args, **kwargs: None)

PHONE_LINK_PROCESSES = {"phoneexperiencehost.exe", "callingshellapp.exe", "yourphone.exe"}
ACCEPT = re.compile(r"^(accept|answer)\b", re.I)
HANG_UP = re.compile(r"^(end call|hang up|end)\b", re.I)
CALL = re.compile(r"^(call|dial)$", re.I)
TIMER = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
END_BUTTON_ID = "MiniEndButton"
MAIN_WINDOW_BUTTON_ID = "ConnectivityCardOpenButton"
MAX_DEPTH = 14
DIAL_PAD_DEPTH = 30
LOOKS = 3
TROUBLE_AFTER = 10  # failed looks in a row
ACCEPTED_WITHIN = 3.0  # seconds before trying the pop-up's button as well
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
        try:
            process = _process_name(window.ProcessId)
            if process in PHONE_LINK_PROCESSES:
                result.append(_read(window))
            elif process.startswith("shell") or (window.Name or "").lower() == "new notification":
                notice = _read(window)
                # Teams, WhatsApp and others also show "Accept" here, so the sender must be Phone Link.
                if any("phone link" in text.lower() for text in [notice.title, *notice.texts, *(b[0] for b in notice.buttons)]):
                    result.append(notice)
        except COMError:  # this window closed while it was being read
            continue
    return result


def press(button) -> None:
    try:
        pattern = button.GetInvokePattern()
        if pattern:
            pattern.Invoke()
        else:
            button.Click(simulateMove=False)
    except COMError:  # the window often closes because of the press; pressing twice could place a second call
        pass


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


def running_call_timer(windows: list) -> str | None:
    """The time that Phone Link shows next to the End button."""
    shown = (TIMER.search(text) for w in windows if w.end_button and not w.accept_button for text in [w.title, *w.texts])
    return next((found[0] for found in shown if found), None)


def _shows_number(control, number: str) -> bool:
    texts = [control.Name or ""]
    if control.ControlTypeName == "EditControl" and (pattern := control.GetValuePattern()):
        texts.append(pattern.Value or "")
    return any(re.sub(r"\D", "", text).endswith(re.sub(r"\D", "", number)[-10:]) for text in texts)


def _call_buttons(area) -> list:
    return [c for c, _ in ui.WalkControl(area, maxDepth=DIAL_PAD_DEPTH)
            if c.ControlTypeName == "ButtonControl" and CALL.match(INVISIBLE.sub("", c.Name or "").strip()) and c.IsEnabled]


def find_call_button(number: str):
    """The Call button that belongs to `number`. Phone Link also lists other people, and they must never be called."""
    for window in ui.GetRootControl().GetChildren():
        if _process_name(window.ProcessId) not in PHONE_LINK_PROCESSES:
            continue
        shown = [c for c, _ in ui.WalkControl(window, maxDepth=DIAL_PAD_DEPTH) if _shows_number(c, number)]
        typed = [c for c in shown if c.ControlTypeName == "EditControl"]
        for area in typed or shown:
            # Go outwards from the number until a Call button is in reach. Two at once would be a guess.
            while area:
                if buttons := _call_buttons(area):
                    if len(buttons) == 1:
                        return buttons[0]
                    break
                if ui.ControlsAreSame(area, window):
                    break
                area = area.GetParentControl()
    return None


class PhoneControl:
    """Windows ties its accessibility and sound objects to one thread, so all phone work happens on this one."""

    def __init__(self, calls=None):
        self._failures = 0
        self._calls = calls or WindowsCalls()
        self.caller = None  # the best name known for this call; cleared when the call is over
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="phone", initializer=self._prepare)

    def _prepare(self):
        self._windows_access = ui.UIAutomationInitializerInThread()

    async def do(self, work, *args):
        return await asyncio.get_running_loop().run_in_executor(self._thread, work, *args)

    async def look(self, work, otherwise=None):
        """Windows fails now and then while calls and windows open or close. Looks again, and then says `otherwise`."""
        def tries():
            for _ in range(LOOKS):
                try:
                    found = work()
                    self._failures = 0
                    return found
                except COMError:
                    time.sleep(0.2)
            self._failures += 1
            if self._failures == TROUBLE_AFTER:
                print("   Windows doesn't let me see Phone Link any more. If calls are missed, press Ctrl+C and start me again.")
            return otherwise
        return await self.do(tries)

    def _call(self, *statuses):
        return next((c for c in self._calls.all() if c.status in statuses), None)

    async def ringing(self) -> str | None:
        """The caller's name or number while the phone rings, else None. Phone Link's pop-up is not needed for this."""
        def look():
            call = self._call("Incoming")
            if call is None and self._call("Talking", "Held"):
                return None  # the pop-up can stay on the screen for a moment
            window = next((w for w in phone_windows() if w.accept_button), None)
            if call is None and window is None:
                return None
            # Windows often knows only the number. The pop-up, when there is one, also has the contact's name.
            name = (call and call.name) or (window and caller_name(window))
            self.caller = name or self.caller or call.number or "Unknown"
            return self.caller
        return await self.look(look)

    async def picked_up(self) -> bool:
        return await self.look(lambda: self._call("Talking") is not None or in_call(phone_windows()), False)

    async def sound_is_open(self) -> bool:
        return await self.look(phone_sound_is_open, False)

    async def connected(self) -> bool:
        """The sound can stop for a moment when the phone changes from ringing to talking, so look twice."""
        for wait in (1.0, 0):
            if await self.look(lambda: self._call("Talking", "Held") is not None or phone_sound_is_open() or in_call(phone_windows()), False):
                return True
            await asyncio.sleep(wait)
        return False

    async def dial(self, number: str) -> None:
        """Opens Phone Link with the number filled in. press_call() starts the call."""
        await self.do(os.startfile, f"tel:{number}")

    async def press_call(self, number: str) -> bool:
        def go():
            button = find_call_button(number)
            if button:
                press(button)
            return button is not None
        return await self.look(go, False)

    async def calling(self) -> bool:
        """True from the moment the phone dials until the call is over."""
        return await self.look(lambda: in_call(phone_windows()) or phone_sound_is_open(), False)

    async def call_timer(self) -> str | None:
        return await self.look(lambda: running_call_timer(phone_windows()))

    async def answer(self) -> None:
        def go():
            call = self._call("Incoming")
            if call and self._calls.accept(call):
                deadline = time.monotonic() + ACCEPTED_WITHIN
                while time.monotonic() < deadline:
                    if not self._call("Incoming"):
                        return
                    time.sleep(0.2)
            window = next((w for w in phone_windows() if w.accept_button), None)
            if window:
                press(window.accept_button)
        await self.look(go)

    async def hang_up(self) -> bool:
        """False when neither Phone Link nor Windows can end the call, so only the caller or the phone can."""
        def go():
            window = next((w for w in phone_windows() if w.end_button), None)
            if window:
                press(window.end_button)
                return True
            call = self._call("Talking", "Held")
            return call is not None and self._calls.end(call)
        return await self.look(go, False)
