"""The linked phone's calls as Windows itself knows them. This works with notifications off, unlike Phone Link's pop-up."""
import json
import queue
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

SCRIPT = Path(__file__).with_name("phone_calls.ps1")
COMMAND = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)]
FIRST_ANSWER_WITHIN, ANSWER_WITHIN = 20.0, 8.0  # seconds; PowerShell needs a moment to start
GIVE_UP_AFTER = 3  # failures in a row


@dataclass
class Call:
    id: str
    status: str  # Lost, Incoming, Dialing, Talking, Held or Ended
    name: str = ""
    number: str = ""


class WindowsCalls:
    """Every method is quiet about trouble: the caller then falls back to Phone Link's pop-up."""

    def __init__(self, command=COMMAND):
        self._command, self._process, self._answers = command, None, None
        self._failures = 0

    def _start(self) -> None:
        self._process = subprocess.Popen(self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._answers = queue.Queue()

        def read(lines, answers):
            for line in lines:
                answers.put(line)
            answers.put("")  # it stopped

        threading.Thread(target=read, args=(self._process.stdout, self._answers), daemon=True).start()

    def _ask(self, command: str) -> dict:
        if self._failures >= GIVE_UP_AFTER:
            return {}
        try:
            wait = ANSWER_WITHIN
            if self._process is None:
                self._start()
                wait = FIRST_ANSWER_WITHIN
            self._process.stdin.write(command + "\n")
            self._process.stdin.flush()
            answer = json.loads(self._answers.get(timeout=wait))
            problem = answer.get("error") if command == "calls" else None
        except (OSError, ValueError, queue.Empty) as e:
            answer, problem = {}, type(e).__name__
            self.close()  # a late answer must not be taken for the next one
        self._failures = self._failures + 1 if problem else 0
        if self._failures == GIVE_UP_AFTER:
            print(f"   Windows can't tell me about calls ({problem}). I will use Phone Link's pop-up, so keep its notifications on.")
            self.close()
        return answer

    def close(self) -> None:
        if self._process:
            self._process.kill()
            self._process = None

    def all(self) -> list[Call]:
        return [Call(**call) for call in self._ask("calls").get("calls", [])]

    def accept(self, call: Call) -> bool:
        return self._ask(f"accept {call.id}").get("result") == "Succeeded"

    def end(self, call: Call) -> bool:
        return self._ask(f"end {call.id}").get("result") == "Succeeded"
