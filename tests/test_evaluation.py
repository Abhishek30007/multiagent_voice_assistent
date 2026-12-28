"""Questions the assistant once got wrong in the accuracy test must stay right."""
import json

import pytest

from app.agent import nodes
from evaluation.run import FOLDER, ask_all, is_right


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["practice", "final"])
async def test_fixed_answers_stay_right(name, monkeypatch):
    monkeypatch.setattr(nodes.settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(nodes, "_now_local", nodes._now_local)  # the test changes the clock; put it back afterwards
    questions = [json.loads(line) for line in (FOLDER / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    wrong = [(r["question"], r["answer"]) for r in await ask_all(questions) if not r["right"]]
    assert not wrong


def test_private_details_are_never_right():
    question = {"expect": "Google"}
    assert is_right(question, "Google sent a code.")
    assert not is_right(question, "Google sent the code 482913.")
