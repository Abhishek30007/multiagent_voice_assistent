"""
Answers your phone calls with your AI agents, through Windows Phone Link.

    python -m phone_assistant                   answers when you don't pick up within 12 seconds
    python -m phone_assistant --answer always   answers every call right away
    python -m phone_assistant --answer ask      answers only when you press A
    python -m phone_assistant --answer phone    your phone's own auto answer picks up, and the assistant talks
    python -m phone_assistant --try             talk to it with the laptop's microphone, without a phone call
    python -m phone_assistant --times           shows how fast it has answered so far
    python -m phone_assistant --fix-microphone  puts your own microphone back, if it stayed on VB-CABLE

You can also call someone from the dashboard, and the assistant talks to them.

While the phone rings, press A to hand the call to the assistant, or M if you will take it yourself.
Your backend must be running (http://localhost:8000).
"""
import argparse
import asyncio
import contextlib
import ctypes
import msvcrt
import sys
import time
import urllib.request
import uuid

from phone_assistant import timing
from phone_assistant.audio import CallAudio, find_devices
from phone_assistant.conversation import GREETING, Conversation
from phone_assistant.dashboard import Dashboard
from phone_assistant.models import ensure_models
from phone_assistant.outgoing import place_call
from phone_assistant.phone_link import PhoneControl
from phone_assistant.speech import Ears, Voice
from phone_assistant.windows_audio import CABLE_SPEAKER, cable_as_call_microphone, cable_mic, restore_microphone

KEEP_AWAKE, KEEP_AWAKE_OFF = 0x80000001, 0x80000000
CONNECT_WITHIN = 15


def options():
    p = argparse.ArgumentParser(prog="phone_assistant", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--answer", choices=("missed", "always", "ask", "phone"), default="missed", help="when the assistant picks up")
    p.add_argument("--after", type=float, default=12, help="with --answer missed: seconds of ringing before it picks up")
    p.add_argument("--phone-delay", type=float, default=3, help="with --answer phone: the auto answer delay set on your phone, in seconds")
    p.add_argument("--hear", default="speaker", help='where the caller is heard: "speaker", "microphone" or a device name')
    p.add_argument("--backend", default="http://127.0.0.1:8000")
    p.add_argument("--try", dest="practice", action="store_true", help="talk to it without a phone call")
    p.add_argument("--times", action="store_true", help="show how fast it has answered so far, and stop")
    p.add_argument("--fix-microphone", action="store_true", help="put your own microphone back and stop")
    return p.parse_args()


def backend_is_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/v1/health", timeout=5) as reply:
            return reply.status == 200
    except OSError:
        return False


def request_sync(url: str) -> None:
    """Asks the backend to fetch the newest emails and events. The call goes on whatever happens here."""
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{url}/api/v1/sync/incoming_call", method="POST"), timeout=5):
            print("   Updating Gmail and Calendar for this call.")
    except OSError as e:
        print(f"   Gmail and Calendar could not be updated ({e}). Answers will use the last sync.")


def pressed_key() -> str:
    key = ""
    while msvcrt.kbhit():
        key = msvcrt.getwch().lower()
    return key


async def talk(args, ears, voice, hear: str, speak: str, caller: str, still_connected, show=print, greeting: str = GREETING) -> str:
    audio = CallAudio(*find_devices(hear, speak))
    try:
        call_id = f"phone_{uuid.uuid4().hex[:12]}"
        return await Conversation(audio, ears, voice, args.backend, call_id, caller, still_connected, show, greeting, real_call=not args.practice).run()
    finally:
        audio.close()


async def practice(args, ears, voice) -> None:
    async def always():
        return True

    print("Wear earphones, or the assistant will hear itself. Say goodbye to finish.\n")
    print("Finished:", await talk(args, ears, voice, "microphone", "speaker", "Practice", always))


async def should_answer(args, phone) -> bool:
    """Waits while the phone rings. True if the assistant should take the call."""
    wait = {"always": 0, "missed": args.after, "ask": float("inf")}[args.answer]
    started = time.monotonic()
    pressed_key()  # forget keys pressed before the call
    print("   Press A for the assistant, or M to take it yourself.")
    while await phone.ringing() is not None:
        key = pressed_key()
        if key == "m":
            print("   This one is yours.")
            while await phone.ringing() is not None:
                await asyncio.sleep(0.5)
            return False
        if key == "a" or time.monotonic() - started >= wait:
            return True
        await asyncio.sleep(0.2)
    print("   The ringing stopped before the assistant answered.")
    return False


async def pick_up(args, phone) -> bool:
    """Answers through Phone Link. True once the call is connected."""
    if not await should_answer(args, phone):
        return False
    if not await asyncio.to_thread(backend_is_up, args.backend):
        print("   The backend is not running, so the call was left alone.")
        return False
    await phone.answer()
    deadline = time.monotonic() + CONNECT_WITHIN
    while await phone.ringing() is not None or not await phone.connected():
        if time.monotonic() > deadline:
            print("   Phone Link did not connect the call.")
            return False
        await asyncio.sleep(0.3)
    return True


async def phone_picks_up(args, phone) -> bool:
    """Waits for the phone's own auto answer. True once the call is connected."""
    # Phone Link may show nothing at all, so the phone's delay is the fallback for knowing when it answered.
    answered_by = time.monotonic() + args.phone_delay + 2
    while not await phone.picked_up():
        if await phone.ringing() is None and not await phone.connected():
            print("   The ringing stopped before your phone answered.")
            return False
        if time.monotonic() >= answered_by:
            break
        await asyncio.sleep(0.2)
    return True


async def handle_call(args, phone, ears, voice, caller: str) -> None:
    print(f"\n{time.strftime('%H:%M:%S')}  Incoming call: {caller}")
    asyncio.get_running_loop().run_in_executor(None, request_sync, args.backend)  # not awaited, so it never delays the call
    if not await (phone_picks_up if args.answer == "phone" else pick_up)(args, phone):
        return
    print("   Answered.")
    await asyncio.sleep(0.7)  # the sound needs a moment to move to the laptop
    try:
        reason = await talk(args, ears, voice, args.hear, CABLE_SPEAKER, phone.caller or caller, phone.connected)
        print(f"   Call ended: {reason}.")
    finally:
        if not await phone.hang_up() and await phone.connected():
            print("   I can't end this call from the laptop. Waiting for the caller to hang up...")
        while await phone.connected():  # the sound stays open for a moment, and must not look like a new call
            await asyncio.sleep(0.5)


async def call_out(args, phone, ears, voice, dashboard, call: dict) -> None:
    asyncio.get_running_loop().run_in_executor(None, request_sync, args.backend)

    async def conversation(greeting, show, still_connected):
        return await talk(args, ears, voice, args.hear, CABLE_SPEAKER, f"To {call['number']}", still_connected, show, greeting)

    pressed_key()  # forget keys pressed before the call
    await place_call(phone, dashboard, call, pressed_key, conversation)


async def incoming(args, phone) -> str | None:
    caller = await phone.ringing()
    if caller is None and args.answer == "phone" and await phone.sound_is_open():
        return "Unknown"
    return caller


async def main() -> None:
    args = options()
    if args.times:
        print(timing.report())
        return
    if args.fix_microphone:
        name = restore_microphone()
        print(f"Your microphone is {name} again." if name else "Nothing to fix: VB-CABLE is not your default microphone, or no other one is connected.")
        return
    if not backend_is_up(args.backend):
        sys.exit(f"The backend is not running at {args.backend}. Start it first, then run this again.")
    ensure_models()
    print("Loading the speech models...")
    ears, voice = Ears(), Voice()
    if args.practice:
        await practice(args, ears, voice)
        return
    phone = PhoneControl()
    if await phone.do(cable_mic) is None:
        sys.exit("VB-CABLE is not installed, so the assistant can't speak into calls. Get it from https://vb-audio.com/Cable/ and restart.")
    ctypes.windll.kernel32.SetThreadExecutionState(KEEP_AWAKE)
    # Set before any call, because Windows picks the call's microphone as soon as the phone rings.
    microphone = cable_as_call_microphone()
    await phone.do(microphone.__enter__)
    print("While this runs, VB-CABLE is your default microphone. Your own microphone comes back when you press Ctrl+C or close this window.")
    print("Ready. Waiting for calls. Press Ctrl+C to stop.")
    dashboard = Dashboard(args.backend)
    watching = asyncio.create_task(dashboard.watch())
    try:
        while True:
            caller = await incoming(args, phone)
            call = dashboard.take() if caller is None else None
            if caller is None and call is None:
                await asyncio.sleep(0.5)
                continue
            dashboard.busy = True
            try:
                if call:
                    await call_out(args, phone, ears, voice, dashboard, call)
                else:
                    await handle_call(args, phone, ears, voice, caller)
            except Exception as e:  # one bad call must not stop the next one from being answered
                print(f"   Something went wrong with this call: {type(e).__name__}: {e}")
            finally:
                dashboard.busy = False
                phone.caller = None
    finally:
        watching.cancel()
        await phone.do(microphone.__exit__, None, None, None)
        ctypes.windll.kernel32.SetThreadExecutionState(KEEP_AWAKE_OFF)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
