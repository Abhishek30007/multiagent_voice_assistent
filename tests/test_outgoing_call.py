"""Calls started from the dashboard."""
import importlib
import sys
import types
from unittest.mock import MagicMock

import pytest

from app.routes import outgoing as routes
from phone_assistant import outgoing

URL = "http://localhost/api/v1/calls/outgoing"
LAPTOP = {"X-Laptop": "1"}
NUMBER = "+910000000000"


@pytest.fixture(autouse=True)
def desk(monkeypatch):
    monkeypatch.setattr(routes, "desk", routes.Desk())
    return routes.desk


async def post(client, path="", body=None):
    return await client.post(URL + path, json=body, headers=LAPTOP)


@pytest.mark.asyncio
async def test_a_call_goes_to_the_laptop_once_and_reports_back(client):
    await post(client, "/next", {"busy": False})
    assert (await post(client, "", {"number": "+91 00000-00000"})).json()["call"]["status"] == "requested"
    call = (await post(client, "/next", {"busy": False})).json()["call"]
    assert call["number"] == NUMBER
    assert (await post(client, "/next", {"busy": False})).json()["call"] is None
    await post(client, f"/{call['id']}/update", {"status": "talking"})
    await post(client, f"/{call['id']}/update", {"line": "Caller: Hello"})
    shown = (await client.get(URL, headers=LAPTOP)).json()["call"]
    assert (shown["status"], shown["lines"]) == ("talking", ["Caller: Hello"])
    assert (await post(client, "", {"number": NUMBER})).status_code == 409
    await post(client, "/hang_up")
    assert (await post(client, "/next", {"busy": True})).json()["hang_up"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("url, headers", [
    ("http://some-words.trycloudflare.com/api/v1/calls/outgoing", LAPTOP),  # the public demo link
    (URL, {}),  # another website open in the same browser
])
async def test_nobody_else_can_use_the_phone(client, url, headers):
    await post(client, "/next", {"busy": False})
    assert (await client.post(url, json={"number": NUMBER}, headers=headers)).status_code == 403
    assert (await client.get(url, headers=headers)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("number", ["112", "100", "*21*0000000000#", "hello", "", "+9100000000000000000"])
async def test_only_full_phone_numbers(client, number):
    await post(client, "/next", {"busy": False})
    assert (await post(client, "", {"number": number})).status_code == 422


@pytest.mark.asyncio
async def test_no_call_when_the_assistant_is_not_running(client):
    assert (await post(client, "", {"number": NUMBER})).status_code == 503


@pytest.mark.asyncio
async def test_an_old_request_is_never_dialled(client, desk):
    await post(client, "/next", {"busy": False})
    await post(client, "", {"number": NUMBER})
    desk.requested_at -= routes.TAKEN_WITHIN + 1
    assert (await post(client, "/next", {"busy": False})).json()["call"] is None


class FakePhone:
    """`timers` is what Phone Link shows on each look: None while it rings. The call ends after the last one."""

    def __init__(self, timers, finds_button=True):
        self.timers, self.finds_button = list(timers), finds_button
        self.up, self.hung_up = False, False

    async def dial(self, number):
        self.dialled = number

    async def press_call(self, number):
        self.up = self.finds_button
        return self.finds_button

    async def calling(self):
        return self.up

    connected = calling

    async def call_timer(self):
        if not self.timers:
            self.up = False
            return None
        return self.timers.pop(0)

    async def hang_up(self):
        self.up, self.hung_up = False, True
        return True


async def call_with(phone, monkeypatch, key="", hang_up=False):
    monkeypatch.setattr(outgoing, "LOOK_EVERY", 0)
    reports, spoken = [], []

    async def talk(greeting, show, still_connected):
        spoken.append(greeting)
        show("Caller: Hello")
        return "goodbye"

    dashboard = types.SimpleNamespace(hang_up=hang_up, report=lambda call_id, **update: reports.append(update))
    await outgoing.place_call(phone, dashboard, {"id": "c1", "number": NUMBER}, lambda: key, talk)
    return spoken, reports


@pytest.mark.asyncio
async def test_talks_only_after_the_other_person_picks_up(monkeypatch):
    phone = FakePhone([None, None, "00:00", "00:00", "00:01"])
    spoken, reports = await call_with(phone, monkeypatch)
    assert phone.dialled == NUMBER and phone.timers == [] and phone.hung_up
    assert spoken == [outgoing.GREETING] and "AI assistant" in outgoing.GREETING
    assert [r["status"] for r in reports if "status" in r] == ["ringing", "talking", "ended"]
    assert {"line": "Caller: Hello"} in reports


@pytest.mark.asyncio
async def test_says_nothing_when_nobody_answers(monkeypatch):
    spoken, reports = await call_with(FakePhone([None, None]), monkeypatch)
    assert spoken == [] and reports[-1]["detail"] == "The call ended before anyone answered"


@pytest.mark.asyncio
async def test_a_call_that_rings_too_long_is_ended(monkeypatch):
    monkeypatch.setattr(outgoing, "RING_FOR", 0)
    phone = FakePhone([None] * 5)
    spoken, reports = await call_with(phone, monkeypatch)
    assert spoken == [] and phone.hung_up and reports[-1]["detail"] == "Nobody answered"


@pytest.mark.asyncio
async def test_hang_up_on_the_dashboard_stops_the_ringing(monkeypatch):
    phone = FakePhone([None] * 5)
    phone.up = True
    spoken, reports = await call_with(phone, monkeypatch, hang_up=True)
    assert spoken == [] and phone.hung_up and reports[-1]["detail"] == "Cancelled"


@pytest.mark.asyncio
async def test_key_a_starts_the_talk_when_no_timer_shows(monkeypatch):
    spoken, _ = await call_with(FakePhone([None] * 5), monkeypatch, key="a")
    assert spoken


@pytest.mark.asyncio
async def test_asks_for_help_when_the_call_button_is_not_found(monkeypatch):
    monkeypatch.setattr(outgoing, "HELP_AFTER", 0)
    monkeypatch.setattr(outgoing, "START_WITHIN", 0.05)
    spoken, reports = await call_with(FakePhone([], finds_button=False), monkeypatch)
    assert spoken == [] and any("press Call there" in r.get("detail", "") for r in reports)
    assert reports[-1]["detail"] == "Phone Link did not start the call"


class FakeCOMError(Exception):
    """Stands in for comtypes.COMError."""


class Control:
    ProcessId = 1
    AutomationId = ""
    IsEnabled = True

    def __init__(self, kind, name="", value=None, children=()):
        self.ControlTypeName, self.Name, self.value, self.children, self.parent = kind + "Control", name, value, children, None
        for child in children:
            child.parent = self

    def GetValuePattern(self):
        return types.SimpleNamespace(Value=self.value)

    def GetParentControl(self):
        return self.parent

    def GetChildren(self):
        return self.children


@pytest.fixture
def phone_link(monkeypatch):
    def walk(control, maxDepth):
        for child in control.children:
            yield child, 1
            yield from walk(child, maxDepth)

    ui = types.SimpleNamespace(Logger=types.SimpleNamespace(), WalkControl=walk, ControlsAreSame=lambda a, b: a is b)
    fakes = {"uiautomation": ui, "comtypes": types.SimpleNamespace(COMError=FakeCOMError), "psutil": MagicMock(), "phone_assistant.windows_audio": MagicMock()}
    for name, module in fakes.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "phone_assistant.phone_link", raising=False)
    module = importlib.import_module("phone_assistant.phone_link")
    monkeypatch.setattr(module, "_process_name", lambda pid: "phoneexperiencehost.exe")
    yield module, lambda *windows: setattr(ui, "GetRootControl", lambda: Control("Pane", children=windows))
    sys.modules.pop("phone_assistant.phone_link", None)


def test_presses_the_call_button_of_the_typed_number_only(phone_link):
    module, show = phone_link
    right = Control("Button", "Call")
    someone_else = Control("Group", children=[Control("Text", "Papa"), Control("Button", "Call")])
    pad = Control("Group", children=[Control("Edit", value="+91 00000 00000"), Control("Button", "1"), right])
    show(Control("Window", "Phone Link", children=[someone_else, pad]))
    assert module.find_call_button(NUMBER) is right


def test_presses_nothing_when_it_would_be_a_guess(phone_link):
    module, show = phone_link
    others = [Control("Group", children=[Control("Text", n), Control("Button", "Call")]) for n in ("Papa", "Bank")]
    show(Control("Window", "Phone Link", children=[Control("Edit", value="+91 00000 00000"), *others]))
    assert module.find_call_button(NUMBER) is None
    show(Control("Window", "Phone Link", children=others[:1]))
    assert module.find_call_button(NUMBER) is None


def test_reads_the_timer_of_the_call_window(phone_link):
    module, _ = phone_link
    window = module.PhoneWindow("Call on PC", ["Papa", "00:07 - Call on PC"], [("End", "MiniEndButton", object())])
    assert module.running_call_timer([window]) == "00:07"
    assert module.running_call_timer([module.PhoneWindow("Phone Link", ["10:32"], [])]) is None


class Vanished(Control):
    @property
    def ProcessId(self):
        raise FakeCOMError("Catastrophic failure")


@pytest.mark.asyncio
async def test_a_window_that_closes_while_being_read_is_skipped(phone_link):
    module, show = phone_link
    call = Control("Window", "Call on PC", children=[Control("Button", "End")])
    module.phone_sound_is_open = lambda: False
    module.ui.UIAutomationInitializerInThread = lambda: None
    show(Vanished("Window"), call)
    assert await module.PhoneControl().calling()


@pytest.mark.asyncio
async def test_windows_errors_never_stop_the_assistant(phone_link, monkeypatch, capsys):
    module, _ = phone_link
    monkeypatch.setattr(module, "time", types.SimpleNamespace(sleep=lambda s: None))
    module.ui.UIAutomationInitializerInThread = lambda: None
    phone, looks = module.PhoneControl(), []

    def fails_once():
        looks.append(1)
        if len(looks) == 1:
            raise FakeCOMError("An event was unable to invoke any of the subscribers")
        return "Papa"

    def fails():
        raise FakeCOMError("Catastrophic failure")

    assert await phone.look(fails_once) == "Papa"
    for _ in range(module.TROUBLE_AFTER):
        assert await phone.look(fails, False) is False
    assert "start me again" in capsys.readouterr().out


def test_pressing_a_button_that_closes_its_window_is_no_error(phone_link):
    module, _ = phone_link

    class Closing:
        def GetInvokePattern(self):
            raise FakeCOMError("gone")

    module.press(Closing())
