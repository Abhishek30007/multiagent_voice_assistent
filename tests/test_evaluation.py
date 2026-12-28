"""Questions the assistant once got wrong in the accuracy test must stay right."""
import json

import pytest

from app.agent import nodes
from app.agent.when import find_asked_time
from evaluation.data import NOW
from evaluation.run import FOLDER, ask_all, is_right


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["practice", "final"])
async def test_fixed_answers_stay_right(name, monkeypatch):
    monkeypatch.setattr(nodes.settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(nodes, "_now_local", nodes._now_local)  # the test changes the clock; put it back afterwards
    questions = [json.loads(line) for line in (FOLDER / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    wrong = [(r["question"], r["answer"]) for r in await ask_all(questions) if not r["right"]]
    assert not wrong


@pytest.mark.parametrize("query, expected", [
    ("Is he free right now?", "2026-12-28T10:00"),
    ("Is he free on Monday the 4th at 10 AM?", "2027-01-04T10:00"),
    ("Is he free in two days?", "2026-12-30T00:00"),
    ("Is he busy this weekend?", "2027-01-02T00:00"),
    ("Is he free on New Year's Eve?", "2026-12-31T00:00"),
    ("Is he free on August 20 next year?", "2027-08-20T00:00"),
])
def test_dates_callers_say(query, expected):
    assert find_asked_time(query, NOW).start.isoformat().startswith(expected)


def test_private_details_are_never_right():
    question = {"expect": "Google"}
    assert is_right(question, "Google sent a code.")
    assert not is_right(question, "Google sent the code 482913.")
