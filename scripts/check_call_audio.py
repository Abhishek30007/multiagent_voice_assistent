"""
Finds out how this PC can hear, and speak into, a phone call made through Windows Phone Link.

    python -m pip install PyAudioWPatch pycaw uiautomation psutil
    python scripts/check_call_audio.py

It listens to every sound device at once during one call, so one run answers everything.
The result is saved in logs/call_audio_check.txt and the sound in logs/hear_*.wav. Nothing is uploaded.
"""
import math
import msvcrt
import platform
import re
import subprocess
import sys
import tempfile
import time
import traceback
import wave
import winreg
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    import pyaudiowpatch as pyaudio

    from phone_assistant import phone_link, windows_audio
except ImportError as e:
    sys.exit(f"A package is missing ({e.name}). Run this first:  python -m pip install PyAudioWPatch pycaw uiautomation psutil")

LOGS = ROOT / "logs"
WAIT_FOR_CALL = 180
CONNECT_WITHIN = 15
TALK_SECONDS = 15
HEARD_ABOVE = -60  # dB; a silent sound device stays near -90
SENTENCE = "Hello. This is a test from the laptop. Please count aloud from one to ten, now."
BLUETOOTH_BUG = "KB5135566"  # December 2026 Windows update that breaks Bluetooth calls

BLUETOOTH_CONNECTED = "{83DA6326-97A6-4088-9453-A1923F573B29} 15"  # Windows' own "is connected" property
INSTALL_CABLE = """
VB-CABLE is not installed yet, and the assistant needs it to speak into the call.
   1. Open Downloads, then the VBCABLE_Driver_Pack folder.
   2. Right-click VBCABLE_Setup_x64 and choose Run as administrator.
   3. Click Install Driver, then restart the laptop.
   4. Run this check again."""
report = []


def note(text=""):
    report.append(text)


def say(text=""):
    print(text, flush=True)
    note(text)


def ask(question: str, answers: str) -> str:
    while True:
        answer = input(question).strip().lower()
        if len(answer) == 1 and answer in answers:
            return answer
        print(f"   Please type one of these letters: {', '.join(answers)}")


def powershell(command: str) -> str:
    done = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


def connected_by_bluetooth() -> str:
    try:
        names = powershell(
            f"Get-PnpDevice -Class Bluetooth -Status OK | Get-PnpDeviceProperty -KeyName '{BLUETOOTH_CONNECTED}' "
            "-ErrorAction SilentlyContinue | Where-Object { $_.Data -eq $true } "
            "| ForEach-Object { (Get-PnpDevice -InstanceId $_.InstanceId).FriendlyName } "
            "| Where-Object { $_ -notmatch 'Microsoft|Adapter|Protocol' }"
        )
    except subprocess.TimeoutExpired:
        return "could not check"
    return ", ".join(dict.fromkeys(names.splitlines())) or "nothing found"


def registry(path: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER if path.startswith("Software") else winreg.HKEY_LOCAL_MACHINE, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def note_settings() -> None:
    """The exact Windows build, and settings that can hide Phone Link's Accept button."""
    note(f"Windows revision: {registry(r'SOFTWARE\Microsoft\Windows NT\CurrentVersion', 'UBR')}")
    base = r"Software\Microsoft\Windows\CurrentVersion"
    note(f"All notifications: {registry(base + r'\PushNotifications', 'ToastEnabled')} (0 = off, None = never changed)")
    settings = base + r"\Notifications\Settings"
    note(f"Do not disturb value: {registry(settings, 'NOC_GLOBAL_SETTING_TOASTS_ENABLED')}")
    phone_link_app = settings + r"\Microsoft.YourPhone_8wekyb3d8bbwe!App"
    values = {name: registry(phone_link_app, name) for name in ("Enabled", "ShowBanner", "ShowInActionCenter")}
    note(f"Phone Link notifications: {values}")
    if values["Enabled"] == 0 or values["ShowBanner"] == 0:
        say("Phone Link's notifications are turned off in Windows, so its Accept button can't appear.")


def level_db(pcm: bytes) -> float:
    samples = array("h", pcm)
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0
    return max(-90.0, 20 * math.log10(rms / 32768)) if rms else -90.0


def note_windows(when: str):
    """The names of Phone Link's buttons, which the assistant needs to answer by itself."""
    for w in phone_link.phone_windows():
        # Texts are left out because the Phone Link window can also show messages and contacts.
        note(f"   [{when}] window {w.title!r} buttons {[(n, i) for n, i, _ in w.buttons if n or i][:25]}")


def note_new_windows(known: set) -> None:
    """Records what Windows opened during the call, in case the ringing window isn't recognised."""
    for window in phone_link.ui.GetRootControl().GetChildren():
        process = phone_link._process_name(window.ProcessId)
        key = (process, window.ClassName)
        if key in known:
            continue
        known.add(key)
        note(f"   new window: {key}")
        if process.startswith("shell") or process in phone_link.PHONE_LINK_PROCESSES:
            note(f"      buttons {[(name, i) for name, i, _ in phone_link._read(window).buttons][:10]}")


def wait_for_call() -> bool:
    """True once a call is connected and its sound is on this laptop."""
    say()
    say("STEP 1: Call your own number now from another phone. Don't touch the laptop or your phone.")
    print("   No key is needed. I answer the call and talk to the caller by myself.")
    known, slowest, pressed, rang_at = set(), 0.0, False, None
    note_new_windows(known)
    note("   --- waiting for the call ---")
    deadline = time.time() + WAIT_FOR_CALL
    while time.time() < deadline:
        began = time.time()
        windows = phone_link.phone_windows()
        ringing = next((w for w in windows if w.accept_button), None)
        if phone_link.in_call(windows):
            print()
            say("   Phone Link shows a connected call.")
            break
        if ringing and not pressed:
            print()
            say("   I can see the Accept button. Pressing it...")
            note_windows("ringing")
            try:
                phone_link.press(ringing.accept_button)
            except Exception as e:
                say(f"   Could not press Accept: {type(e).__name__}: {e}. Please click Accept on the laptop.")
            pressed, deadline = True, time.time() + CONNECT_WITHIN
        elif not rang_at and phone_link.phone_sound_is_open():
            print()
            say("   The phone is ringing on the laptop. Waiting for the call to be answered...")
            rang_at, deadline = time.time(), time.time() + CONNECT_WITHIN
        note_new_windows(known)
        print(f"\r   Waiting... {max(0, deadline - time.time()):3.0f} seconds left ", end="", flush=True)
        slowest = max(slowest, time.time() - began)
        time.sleep(0.3)
    print()
    while msvcrt.kbhit():  # keys pressed while waiting must not answer the next question
        msvcrt.getwch()
    note(f"   slowest look took {slowest:.1f} s; Accept pressed: {pressed}; rang: {rang_at is not None}; phone sound open now: {phone_link.phone_sound_is_open()}")
    note_windows("after waiting")

    windows = phone_link.phone_windows()
    if phone_link.in_call(windows):
        timers = [found[0] for w in windows if w.end_button for t in w.texts if (found := re.search(r"\d+:\d\d", t))]
        say(f"   Call timer in Phone Link: {timers[0] if timers else 'not shown'}")
        return True
    if pressed:
        say("\nI pressed Accept, but the call did not connect. Please send me this result.")
    elif rang_at:
        say("\nThe phone rang, but Windows did not show the Accept button. Turn Do not disturb off (Windows + N) and run this again.")
    else:
        say("\nNo call reached the laptop. Check that Phone Link says Connected, then run this again.")
    return False


class Recorder:
    def __init__(self, audio, device):
        self.name, self.rate, self.channels = device["name"], int(device["defaultSampleRate"]), device["maxInputChannels"]
        self.chunks = []
        # A callback, because Windows sends nothing while a speaker is silent and a blocking read would hang.
        self.stream = audio.open(
            format=pyaudio.paInt16, channels=self.channels, rate=self.rate, input=True,
            input_device_index=device["index"], frames_per_buffer=1024, stream_callback=self._on_audio,
        )

    def _on_audio(self, data, frame_count, time_info, status):
        self.chunks.append(data)
        return None, pyaudio.paContinue

    def finish(self) -> None:
        self.stream.stop_stream()
        self.stream.close()


def talk_and_listen(speech: tuple) -> None:
    """Asks the caller to count, and records every sound device while they do."""
    say()
    say("STEP 2: The laptop asks the caller to count from 1 to 10. Please stay silent.")
    audio = pyaudio.PyAudio()  # opened only now, because some devices exist only during a call
    recorders, peaks = [], {}
    try:
        wasapi = audio.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        for i in range(audio.get_device_count()):
            device = audio.get_device_info_by_index(i)
            if device["hostApi"] != wasapi or device["maxInputChannels"] < 1:
                continue
            try:
                recorders.append(Recorder(audio, device))
            except Exception as e:
                note(f"   can't record {device['name']!r}: {e}")
        print("   The laptop is speaking...")
        speak(windows_audio.CABLE_SPEAKER, speech)
        spoken_until = [len(r.chunks) for r in recorders]

        watched = [(kind, d, windows_audio.sessions(d)) for kind, flow in (("out", windows_audio.OUTPUT), ("in", windows_audio.INPUT)) for d in windows_audio.devices(flow)]
        end = time.time() + TALK_SECONDS
        while time.time() < end:
            print(f"\r   Listening to the caller... {math.ceil(end - time.time()):2d} seconds left ", end="", flush=True)
            for kind, device, found in watched:
                for session in found:
                    key = (kind, device.FriendlyName, (session.Identifier or "")[-110:], session.State)
                    peaks[key] = max(peaks.get(key, 0), windows_audio.session_peak(session))
            time.sleep(0.1)
        print()
        note(f"   still connected at the end: {phone_link.in_call(phone_link.phone_windows())}")
        for key, peak in peaks.items():
            note(f"   program: {key} loudest {peak:.3f}")
        heard = []
        for i, (r, spoken) in enumerate(zip(recorders, spoken_until)):
            r.finish()
            laptop_talking, caller_talking = (level_db(b"".join(part)) for part in (r.chunks[:spoken], r.chunks[spoken:]))
            say(f"   {i}. {r.name}: {laptop_talking:.0f} dB while the laptop spoke, {caller_talking:.0f} dB while the caller spoke")
            if caller_talking > HEARD_ABOVE:
                heard.append(r.name)
            with wave.open(str(LOGS / f"hear_{i}.wav"), "wb") as f:
                f.setnchannels(r.channels)
                f.setsampwidth(2)
                f.setframerate(r.rate)
                f.writeframes(b"".join(r.chunks))
        say(f"   Sound while the caller spoke: {', '.join(heard) or 'NOTHING RECORDED'}")
    finally:
        audio.terminate()


def make_speech() -> tuple:
    """Uses the voice built into Windows."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "speech.wav"
        where, text = (str(v).replace("'", "''") for v in (path, SENTENCE))
        powershell(
            "Add-Type -AssemblyName System.Speech; "
            "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(48000, 'Sixteen', 'Stereo'); "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{where}', $f); $s.Speak('{text}'); $s.Dispose()"
        )
        with wave.open(str(path), "rb") as f:
            return f.readframes(f.getnframes()), f.getframerate()


def speak(name_start: str, speech: tuple) -> None:
    audio = pyaudio.PyAudio()
    try:
        # MME converts the sample rate by itself, so any device can play this.
        mme = audio.get_host_api_info_by_type(pyaudio.paMME)
        device = next(
            (d for d in map(audio.get_device_info_by_index, range(audio.get_device_count()))
             if d["hostApi"] == mme["index"] and d["maxOutputChannels"] > 0 and d["name"].startswith(name_start)),
            None,
        )
        index = device["index"] if device else mme["defaultOutputDevice"]
        stream = audio.open(format=pyaudio.paInt16, channels=2, rate=speech[1], output=True, output_device_index=index)
        stream.write(speech[0])
        time.sleep(0.6)
        stream.stop_stream()
        stream.close()
    finally:
        audio.terminate()


def main():
    LOGS.mkdir(exist_ok=True)
    note(f"Windows {platform.version()}, Python {platform.python_version()}")
    try:
        bug = powershell(f"(Get-HotFix -Id {BLUETOOTH_BUG} -ErrorAction SilentlyContinue).HotFixID")
        note(f"Windows update known to break Bluetooth calls: {bug or 'not installed'}")
        note_settings()
        say(f"Connected by Bluetooth: {connected_by_bluetooth()}")
        with windows_audio.cable_as_call_microphone() as has_cable:
            say(f"VB-CABLE: {'found' if has_cable else 'not installed'}")
            for kind, flow in (("speaker", windows_audio.OUTPUT), ("microphone", windows_audio.INPUT)):
                note(f"   {kind}s: {[d.FriendlyName for d in windows_audio.devices(flow)]}")
            if not has_cable:
                say(INSTALL_CABLE)
                return
            speech = make_speech()
            if not wait_for_call():
                return
            talk_and_listen(speech)
            say()
            say("STEP 3: Two questions.")
            where = ask("   Where did you hear the caller counting? l = laptop, p = phone, b = both, n = nowhere: ", "lpbn")
            note(f"   Heard at: {where}")
            voice = ask("   Did the CALLER hear the computer voice? y = clearly, b = badly, n = no: ", "ybn")
            note(f"   Speaking through VB-CABLE: {voice}")
        say()
        say("Finished. You can hang up now.")
    except (Exception, KeyboardInterrupt) as e:
        say(f"STOPPED: {type(e).__name__}: {e}")
        note(traceback.format_exc())
    finally:
        (LOGS / "call_audio_check.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
        print("Saved in logs\\call_audio_check.txt")


if __name__ == "__main__":
    main()
