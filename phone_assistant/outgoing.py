"""Places the calls you start from the dashboard, through Phone Link."""
import asyncio
import time

GREETING = "Hello, I'm Abhishek's AI assistant, calling for him. You can ask me about his schedule, or leave him a message. How may I help you?"
HELP_AFTER = 15.0  # seconds before asking you to press Call in Phone Link yourself
START_WITHIN = 60.0
RING_FOR = 60.0
LOOK_EVERY = 0.4


async def start(phone, number: str, cancelled, tell) -> str | None:
    """Dials. Returns None once the phone is calling, or why it is not."""
    began = time.monotonic()
    await phone.dial(number)
    pressed = asked = False
    while not await phone.calling():
        if cancelled():
            return "Cancelled"
        waited = time.monotonic() - began
        if not pressed:
            pressed = await phone.press_call(number)
        if waited > HELP_AFTER and not asked:
            asked = True
            tell("Phone Link is not calling yet. If it shows the number, press Call there. If Windows asks which app to use, choose Phone Link.")
        if waited > START_WITHIN:
            return "Phone Link did not start the call"
        await asyncio.sleep(LOOK_EVERY)
    return None


async def wait_for_answer(phone, cancelled, key) -> str | None:
    """Returns None once the other person picks up, or why the call is over."""
    began, timers, gone = time.monotonic(), set(), 0
    while True:
        if cancelled():
            return "Cancelled"
        if key() == "a":
            return None
        # Phone Link counts the time from the moment the other person picks up. A running timer has shown two values.
        if timer := await phone.call_timer():
            timers.add(timer)
            if len(timers) > 1:
                return None
        gone = 0 if await phone.calling() else gone + 1
        if gone >= 3:
            return "The call ended before anyone answered"
        if time.monotonic() - began > RING_FOR:
            return "Nobody answered"
        await asyncio.sleep(LOOK_EVERY)


async def place_call(phone, dashboard, call: dict, key, talk) -> None:
    """`talk(greeting, show, still_connected)` holds the conversation and returns why it ended."""
    number, result = call["number"], "Something went wrong"

    def tell(detail: str) -> None:
        print(f"   {detail}")
        dashboard.report(call["id"], detail=detail)

    def show(line: str) -> None:
        print(line)
        dashboard.report(call["id"], line=line)

    def cancelled() -> bool:
        return dashboard.hang_up

    async def still_connected() -> bool:
        return not cancelled() and await phone.connected()

    print(f"\n{time.strftime('%H:%M:%S')}  Calling {number} for the dashboard.")
    try:
        problem = await start(phone, number, cancelled, tell)
        if problem is None:
            dashboard.report(call["id"], status="ringing")
            print("   Ringing. If they answer and I stay silent, press A.")
            problem = await wait_for_answer(phone, cancelled, key)
        if problem is None:
            dashboard.report(call["id"], status="talking")
            print("   They answered.")
            result = f"Call ended: {await talk(GREETING, show, still_connected)}"
        else:
            result = problem
    finally:
        # The dashboard may have been told to stop just as the call began, so look for a call in every case.
        if await phone.connected() and not await phone.hang_up():
            tell("I can't end this call from the laptop. Please end it on your phone.")
        while await phone.connected():
            await asyncio.sleep(0.5)
        print(f"   {result}.")
        dashboard.report(call["id"], status="ended", detail=result)
