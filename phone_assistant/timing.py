"""How long callers wait: from their last word to the first sound of the answer. Kept in logs/answer_times.csv on this PC."""
import csv
import statistics
import time
from pathlib import Path

FILE = Path(__file__).resolve().parents[1] / "logs" / "answer_times.csv"
# Milliseconds after the caller's last word. The steps overlap, so they don't add up.
STEPS = ("pause_noticed", "words_known", "answer_known", "voice_ready", "turn_over", "first_sound")
COLUMNS = ("when", "call", "real_call", "kind", "gemini", *STEPS)


class Stopwatch:
    """The steps of one answer."""

    def __init__(self, last_word: float):
        self.last_word = last_word
        self.steps: dict[str, int] = {}
        self.kind, self.gemini = "", False

    def mark(self, step: str, at: float | None = None) -> None:
        self.steps[step] = round(((at or time.monotonic()) - self.last_word) * 1000)


def save(watch: Stopwatch, call_id: str, real_call: bool, file: Path | None = None) -> None:
    file = file or FILE
    try:
        file.parent.mkdir(exist_ok=True)
        new = not file.exists()
        with open(file, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if new:
                writer.writerow(COLUMNS)
            writer.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), call_id, int(real_call), watch.kind, int(watch.gemini), *(watch.steps.get(s, "") for s in STEPS)])
    except OSError as e:  # for example when the file is open in Excel
        print(f"   The answer time was not saved: {e}")


def _line(name: str, rows: list[dict]) -> str:
    times = sorted(int(r["first_sound"]) for r in rows)
    slow = times[min(len(times) - 1, int(len(times) * 0.95))]
    under = sum(t <= 800 for t in times) * 100 // len(times)
    return f"   {name:<34}{len(times):>8}{statistics.median(times):>9.0f} ms{slow:>9} ms{under:>9}%"


def report(file: Path | None = None) -> str:
    file = file or FILE
    if not file.exists():
        return "No answers have been timed yet. Make a call first."
    with open(file, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["first_sound"]]
    lines = ["From the caller's last word to the first sound of the answer, on this laptop.",
             "The caller hears it a little later, because of Bluetooth and the phone network."]
    for title, real in (("Real calls", "1"), ("Practice (--try)", "0")):
        chosen = [r for r in rows if r["real_call"] == real]
        if not chosen:
            continue
        lines += ["", f"{title:<37}{'answers':>8}{'typical':>12}{'slow (95%)':>12}{'<= 800 ms':>10}"]
        without = [r for r in chosen if r["gemini"] == "0"]
        for kind in sorted({r["kind"] for r in without}):
            lines.append(_line(kind, [r for r in without if r["kind"] == kind]))
        if without:
            lines.append(_line("All without Gemini", without))
        if with_gemini := [r for r in chosen if r["gemini"] == "1"]:
            lines.append(_line("With Gemini", with_gemini))
    return "\n".join(lines)
