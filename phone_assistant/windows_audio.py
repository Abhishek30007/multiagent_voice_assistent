"""Windows sound devices: which exist, which are in use, and which microphone calls use."""
import ctypes
import json
from contextlib import contextmanager
from pathlib import Path

import comtypes
from comtypes import COMError
from pycaw.constants import DEVICE_STATE, EDataFlow, ERole
from pycaw.pycaw import AudioSession, AudioUtilities, IAudioMeterInformation, IAudioSessionControl2

OUTPUT, INPUT = EDataFlow.eRender.value, EDataFlow.eCapture.value
CABLE_MIC = "CABLE Output"  # VB-CABLE: what is played into "CABLE Input" comes out of this microphone
CABLE_SPEAKER = "CABLE Input"
ROLES = (ERole.eConsole, ERole.eMultimedia, ERole.eCommunications)
NORMAL_MICROPHONE = Path(__file__).parents[1] / "logs" / "normal_microphone.json"
CLOSE, LOGOFF, SHUTDOWN = 2, 5, 6  # Windows console events


def devices(flow: int) -> list:
    return AudioUtilities.GetAllDevices(flow, DEVICE_STATE.ACTIVE.value)


def default_id(flow: int, role: ERole) -> str | None:
    try:
        return AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(flow, role.value).GetId()
    except COMError:  # there is no default device
        return None


def sessions(device) -> list:
    """Every program currently attached to one sound device."""
    found = device.AudioSessionManager.GetSessionEnumerator()
    return [AudioSession(found.GetSession(i).QueryInterface(IAudioSessionControl2)) for i in range(found.GetCount())]


def session_peak(session) -> float:
    return session._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue()


def carries_phone_call(session) -> bool:
    """Windows plays a Bluetooth call through svchost, tagged with the phone's own device id.

    Found by phonelink-call-recorder (MIT): https://github.com/t9630600-hue/phonelink-call-recorder
    """
    identifier = session.Identifier or ""
    _, tag, source = identifier.rpartition("%b{")
    return session.State == 1 and "svchost.exe" in identifier.lower() and bool(tag) and not source.startswith("00000000-0000")


def cable_mic():
    return next((d for d in devices(INPUT) if (d.FriendlyName or "").startswith(CABLE_MIC)), None)


def is_cable(device_id: str | None) -> bool:
    return any(d.id == device_id for d in devices(INPUT) if (d.FriendlyName or "").startswith("CABLE"))


def remember_microphones() -> None:
    """Kept in a file, so that even a sudden stop does not lose which microphone was yours."""
    NORMAL_MICROPHONE.parent.mkdir(exist_ok=True)
    NORMAL_MICROPHONE.write_text(json.dumps({role.name: default_id(INPUT, role) for role in ROLES}))


def restore_microphone() -> str | None:
    """Where VB-CABLE is the default microphone, puts your own one back. Returns its name, or None if nothing changed."""
    try:
        saved = json.loads(NORMAL_MICROPHONE.read_text())
    except (OSError, ValueError):
        saved = {}
    own = {d.id: d.FriendlyName or "" for d in devices(INPUT) if not (d.FriendlyName or "").startswith("CABLE")}
    likely = sorted(own, key=lambda i: "microphone" not in own[i].lower())
    restored = None
    for role in ROLES:
        if is_cable(default_id(INPUT, role)):
            device_id = saved.get(role.name) if saved.get(role.name) in own else next(iter(likely), None)
            if device_id:
                AudioUtilities.SetDefaultDevice(device_id, [role])
                restored = own[device_id]
    return restored


def _restore_when_window_closes():
    """Closing the window with X, signing out or shutting down skips all Python cleanup, but Windows calls this first."""
    def closing(event: int) -> bool:
        if event in (CLOSE, LOGOFF, SHUTDOWN):
            comtypes.CoInitialize()  # Windows runs this on a thread of its own
            restore_microphone()
        return False  # let the program stop as usual

    handler = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(closing)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)
    return handler


@contextmanager
def cable_as_call_microphone():
    """Makes calls listen to the assistant instead of the real microphone, then puts the old one back."""
    cable = cable_mic()
    if cable is None:
        yield False
        return
    restore_microphone()  # an earlier run may have been stopped before it could
    remember_microphones()
    handler = _restore_when_window_closes()
    try:
        AudioUtilities.SetDefaultDevice(cable.id, list(ROLES))
        yield True
    finally:
        restore_microphone()
        ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, False)
