import pytest

from app.agent.nodes import _is_greeting, evidence_validation_node, response_agent_node, supervisor_node
from app.agent.state import new_agent_state


@pytest.mark.parametrize("query", ["hello", "hi, who are you?", "hey there", "who are you", "what can you do?", "help me"])
def test_real_greetings_match(query):
    assert _is_greeting(query) is True


@pytest.mark.parametrize("query", ["his schedule tomorrow?", "high priority emails", "history of calls", "helping him prepare", "helpful summary"])
def test_non_greeting_prefixes_do_not_match(query):
    assert _is_greeting(query) is False


def test_his_schedule_routes_to_calendar_not_greeting():
    state = new_agent_state(query="His schedule tomorrow?")
    routed = supervisor_node(state)
    assert routed["route"] == "calendar"

    state.update(routed)
    validated = evidence_validation_node(state)
    assert validated["evidence_valid"] is False

    state.update(validated)
    reply = response_agent_node(state)
    assert "don't have verified information" in reply["response_text"]
