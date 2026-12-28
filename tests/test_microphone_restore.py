"""Your own microphone must come back however the phone assistant stops. Windows itself is faked here."""
import ctypes
import enum
import importlib
import sys
from types import ModuleType, SimpleNamespace

import pytest

MIC, HEADSET, CABLE = "mic", "headset", "cable"


@pytest.fixture
def pc(monkeypatch, tmp_path):
    roles = enum.Enum("ERole", {"eConsole": 0, "eMultimedia": 1, "eCommunications": 2})
    names = {CABLE: "CABLE Output (VB-Audio Virtual Cable)", HEADSET: "Headset (Phone)", MIC: "Microphone (Realtek)"}
    state = SimpleNamespace(names=names, default={0: MIC, 1: MIC, 2: HEADSET}, handlers=[], running=None)

    class Utilities:
        @staticmethod
        def GetAllDevices(flow, active):
            return [SimpleNamespace(id=i, FriendlyName=n) for i, n in names.items()]

        @staticmethod
        def GetDeviceEnumerator():
            return SimpleNamespace(GetDefaultAudioEndpoint=lambda flow, role: SimpleNamespace(GetId=lambda: state.default[role]))

        @staticmethod
        def SetDefaultDevice(device_id, for_roles):
            state.default.update({r.value: device_id for r in for_roles})

    one = SimpleNamespace(value=1)
    fakes = {
        "comtypes": {"COMError": OSError, "CoInitialize": lambda: None},
        "pycaw": {},
        "pycaw.constants": {"DEVICE_STATE": SimpleNamespace(ACTIVE=one), "EDataFlow": SimpleNamespace(eRender=one, eCapture=one), "ERole": roles},
        "pycaw.pycaw": {"AudioUtilities": Utilities, "AudioSession": None, "IAudioMeterInformation": None, "IAudioSessionControl2": None},
    }
    for name, content in fakes.items():
        module = ModuleType(name)
        module.__dict__.update(content)
        monkeypatch.setitem(sys.modules, name, module)
    kernel = SimpleNamespace(SetConsoleCtrlHandler=lambda h, add: state.handlers.append(h) if add else state.handlers.remove(h))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *types: lambda function: function, raising=False)
    monkeypatch.delitem(sys.modules, "phone_assistant.windows_audio", raising=False)
    state.audio = importlib.import_module("phone_assistant.windows_audio")
    monkeypatch.setattr(state.audio, "NORMAL_MICROPHONE", tmp_path / "logs" / "normal_microphone.json")
    yield state
    if state.running:
        state.running.__exit__(None, None, None)
    sys.modules.pop("phone_assistant.windows_audio", None)


BEFORE = {0: MIC, 1: MIC, 2: HEADSET}
ALL_CABLE = {0: CABLE, 1: CABLE, 2: CABLE}


def test_normal_stop(pc):
    with pc.audio.cable_as_call_microphone():
        assert pc.default == ALL_CABLE
    assert pc.default == BEFORE and pc.handlers == []


def test_closing_the_window(pc):
    pc.running = pc.audio.cable_as_call_microphone()
    pc.running.__enter__()
    pc.handlers[0](0)  # Ctrl+C is left to Python
    assert pc.default == ALL_CABLE
    pc.handlers[0](2)
    assert pc.default == BEFORE


def test_next_start_repairs_a_sudden_stop(pc):
    pc.running = pc.audio.cable_as_call_microphone()
    pc.running.__enter__()  # killed here: nothing is cleaned up
    with pc.audio.cable_as_call_microphone():
        assert pc.default == ALL_CABLE
    assert pc.default == BEFORE


def test_cable_left_over_with_nothing_remembered(pc):
    pc.default.update(ALL_CABLE)
    assert pc.audio.restore_microphone() == "Microphone (Realtek)"
    assert pc.default == {0: MIC, 1: MIC, 2: MIC}


def test_remembered_microphone_is_unplugged(pc):
    pc.running = pc.audio.cable_as_call_microphone()
    pc.running.__enter__()
    del pc.names[HEADSET]
    pc.audio.restore_microphone()
    assert pc.default == {0: MIC, 1: MIC, 2: MIC}


def test_a_microphone_you_chose_meanwhile_is_kept(pc):
    with pc.audio.cable_as_call_microphone():
        pc.default[0] = HEADSET
    assert pc.default[0] == HEADSET
