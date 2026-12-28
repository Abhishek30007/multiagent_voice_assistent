"""The assistant's line to the dashboard: takes the calls you start there, and reports how they go."""
import asyncio
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ASK_EVERY = 1.0
TOO_OLD = 10.0  # don't dial a request that had to wait, for example behind an incoming call


class Dashboard:
    def __init__(self, backend: str):
        self._url = f"{backend}/api/v1/calls/outgoing"
        self._asking = ThreadPoolExecutor(1, thread_name_prefix="dashboard")
        self._reporting = ThreadPoolExecutor(1, thread_name_prefix="report")  # one thread, so reports stay in order
        self._waiting: tuple[dict, float] | None = None
        self.busy = False
        self.hang_up = False

    def _post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(
            self._url + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Laptop": "1"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return json.loads(reply.read())
        except (OSError, ValueError):  # the backend is restarting: calls must go on without the dashboard
            return {}

    async def watch(self) -> None:
        while True:
            reply = await asyncio.get_running_loop().run_in_executor(self._asking, self._post, "/next", {"busy": self.busy})
            if reply.get("call"):
                self._waiting = reply["call"], time.monotonic()
            self.hang_up = bool(reply.get("hang_up"))
            await asyncio.sleep(ASK_EVERY)

    def take(self) -> dict | None:
        """The call to place now, if there is one."""
        if not self._waiting:
            return None
        (call, since), self._waiting = self._waiting, None
        if time.monotonic() - since > TOO_OLD:
            self.report(call["id"], status="ended", detail="The phone was busy with another call")
            return None
        return call

    def report(self, call_id: str, **update) -> None:
        self._reporting.submit(self._post, f"/{call_id}/update", update)
