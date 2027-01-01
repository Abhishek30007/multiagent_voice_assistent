"""Noticing and answering calls through Windows, with Phone Link's pop-up as the backup."""
import importlib
import sys
import types
from unittest.mock import MagicMock

import pytest

from phone_assistant import windows_calls
from phone_assistant.windows_calls import Call, WindowsCalls

NUMBER = "+910000000000"


class FakeCalls:
    def __init__(self, *calls, accepts=True):
        self.calls, self.accepts, self.ended = list(calls), accepts, []

    def all(self):
        return self.calls

    def accept(self, call):
        if self.accepts:
            call.status = "Talking"
        return self.accepts

    def end(self, call):
        self.ended.append(call.id)
        return True


@pytest.fixture
def phone_link(monkeypatch):
    class FakeCOMError(Exception):
        pass

    ui = types.SimpleNamespace(Logger=types.SimpleNamespace(), UIAutomationInitializerInThread=lambda: None)
    fakes = {"uiautomation": ui, "comtypes": types.SimpleNamespace(COMError=FakeCOMError), "psutil": MagicMock(), "phone_assistant.windows_audio": MagicMock()}
    for name, module in fakes.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "phone_assistant.phone_link", raising=False)
    module = importlib.import_module("phone_assistant.phone_link")
    module.pressed = []
    monkeypatch.setattr(module, "ACCEPTED_WITHIN", 0.3)
    monkeypatch.setattr(module, "press", module.pressed.append)
    monkeypatch.setattr(module, "phone_windows", lambda: [])
    monkeypatch.setattr(module, "phone_sound_is_open", lambda: False)
    yield module
    sys.modules.pop("phone_assistant.phone_link", None)


def popup(module, name="Papa"):
    return module.PhoneWindow("New notification", [name, "Incoming Call"], [("Accept", "", "accept button")])


@pytest.mark.asyncio
async def test_a_call_without_a_popup_is_noticed_answered_and_ended(phone_link):
    calls = FakeCalls(Call("50", "Ended", number="+911111111111"), Call("51", "Incoming", number=NUMBER))
    phone = phone_link.PhoneControl(calls)
    assert await phone.ringing() == NUMBER
    await phone.answer()
    assert await phone.ringing() is None and await phone.connected() and await phone.picked_up()
    assert await phone.hang_up() and calls.ended == ["51"]
    assert phone_link.pressed == []


@pytest.mark.asyncio
async def test_an_ended_call_is_not_a_new_one(phone_link):
    phone = phone_link.PhoneControl(FakeCalls(Call("51", "Ended", number=NUMBER)))
    assert await phone.ringing() is None and not await phone.connected() and not await phone.hang_up()


@pytest.mark.asyncio
async def test_the_popup_gives_the_contact_name_and_it_is_kept(phone_link, monkeypatch):
    phone = phone_link.PhoneControl(FakeCalls(Call("51", "Incoming", number=NUMBER)))
    assert await phone.ringing() == NUMBER  # the pop-up can come a little later
    monkeypatch.setattr(phone_link, "phone_windows", lambda: [popup(phone_link)])
    assert await phone.ringing() == "Papa"
    monkeypatch.setattr(phone_link, "phone_windows", lambda: [])
    assert await phone.ringing() == "Papa"


@pytest.mark.asyncio
@pytest.mark.parametrize("calls", [FakeCalls(), FakeCalls(Call("51", "Incoming", number=NUMBER), accepts=False)])
async def test_the_popup_still_works_when_windows_does_not(phone_link, monkeypatch, calls):
    monkeypatch.setattr(phone_link, "phone_windows", lambda: [popup(phone_link)])
    phone = phone_link.PhoneControl(calls)
    assert await phone.ringing() == "Papa"
    await phone.answer()
    assert phone_link.pressed == ["accept button"]


@pytest.mark.asyncio
async def test_the_popup_is_pressed_when_accepting_changes_nothing(phone_link, monkeypatch):
    calls = FakeCalls(Call("51", "Incoming", number=NUMBER))
    calls.accept = lambda call: True
    monkeypatch.setattr(phone_link, "phone_windows", lambda: [popup(phone_link)])
    await phone_link.PhoneControl(calls).answer()
    assert phone_link.pressed == ["accept button"]


def helper(body: str) -> list:
    return [sys.executable, "-u", "-c", f"import sys, time\nfor line in sys.stdin:\n    {body}"]


def test_reads_the_answers_of_the_helper():
    calls = WindowsCalls(helper("""print('{"calls":[{"id":"5","status":"Incoming","name":"","number":"1"}]}' if line == 'calls\\n' else '{"result":"Succeeded"}')"""))
    try:
        assert calls.all() == [Call("5", "Incoming", "", "1")]
        assert calls.accept(Call("5", "Incoming")) and calls.end(Call("5", "Talking"))
    finally:
        calls.close()


@pytest.mark.parametrize("command", [helper("print('{\"error\":\"Access denied\"}')"), helper("sys.exit()"), helper("time.sleep(60)"), ["no-such-program"]])
def test_trouble_with_windows_is_told_once_and_never_raised(command, monkeypatch, capsys):
    monkeypatch.setattr(windows_calls, "FIRST_ANSWER_WITHIN", 1.0)
    monkeypatch.setattr(windows_calls, "ANSWER_WITHIN", 1.0)
    calls = WindowsCalls(command)
    for _ in range(windows_calls.GIVE_UP_AFTER + 2):
        assert calls.all() == []
    assert capsys.readouterr().out.count("Phone Link's pop-up") == 1
    calls.close()
