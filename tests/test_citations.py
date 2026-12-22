from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.agent import nodes as agent_nodes
from app.agent.nodes import evidence_validation_node
from app.agent.state import new_agent_state
from app.config import get_settings


def _sample_evidence():
    return [
        {
            "source_type": "calendar",
            "id": "evt_1",
            "summary": "Team sync",
            "start_time": "2026-12-19T10:00:00Z",
            "end_time": "2026-12-19T10:30:00Z",
            "status": "confirmed",
        },
        {
            "source_type": "email",
            "id": "msg_2",
            "subject": "Interview Invite",
            "sender": "hr@example.com",
            "date": "2026-12-18",
            "category": "Interview",
            "snippet": "Please confirm your slot.",
        },
    ]


def _validated_state(query="What is on Abhishek's schedule?"):
    evidence = _sample_evidence()
    state = new_agent_state(query=query)
    state["retrieved_evidence"] = evidence
    validated = evidence_validation_node(state)
    state.update(validated)
    return state


def test_evidence_validator_numbers_lines_and_builds_refs():
    state = _validated_state()
    lines = state["evidence_summary"].splitlines()

    assert len(lines) == 2
    assert lines[0].startswith("[E1] [Calendar Event] 'Team sync'")
    assert lines[1].startswith("[E2] [Email Message] Subject: 'Interview Invite'")

    assert [s["ref"] for s in state["sources_used"]] == ["E1", "E2"]
    assert state["evidence_refs"]["E1"] == state["sources_used"][0]
    assert state["evidence_refs"]["E2"] == state["sources_used"][1]
    assert state["evidence_refs"]["E1"]["id"] == "evt_1"
    assert state["evidence_refs"]["E2"]["id"] == "msg_2"


def test_valid_citations_stripped_and_filter_sources_used(monkeypatch):
    state = _validated_state()
    monkeypatch.setattr(agent_nodes.settings, "GEMINI_API_KEY", "fake-key")

    with patch.object(
        agent_nodes,
        "generate_gemini_voice_response",
        return_value="According to his calendar, Abhishek has 'Team sync' from 10:00 to 10:30 [E1].",
    ):
        result = agent_nodes.response_agent_node(state)

    assert "[E1]" not in result["response_text"]
    assert result["response_text"] == "According to his calendar, Abhishek has 'Team sync' from 10:00 to 10:30."
    assert len(result["sources_used"]) == 1
    assert result["sources_used"][0]["ref"] == "E1"
    assert result["cited_sources"] == result["sources_used"]
    assert "Response Agent: citation check failed" not in result["audit_trail"]


def test_unknown_citation_id_falls_back_to_deterministic_reply(monkeypatch, caplog):
    state = _validated_state()
    monkeypatch.setattr(agent_nodes.settings, "GEMINI_API_KEY", "fake-key")

    with patch.object(
        agent_nodes,
        "generate_gemini_voice_response",
        return_value="According to his calendar, he has a secret meeting [E9].",
    ):
        result = agent_nodes.response_agent_node(state)

    assert "secret meeting" not in result["response_text"]
    assert "Team sync" in result["response_text"]
    assert "Response Agent: citation check failed" in result["audit_trail"]
    assert result["cited_sources"] == []
    assert any("citation check failed" in rec.message.lower() for rec in caplog.records)


def test_factual_reply_without_citations_falls_back(monkeypatch):
    state = _validated_state()
    monkeypatch.setattr(agent_nodes.settings, "GEMINI_API_KEY", "fake-key")

    with patch.object(
        agent_nodes,
        "generate_gemini_voice_response",
        return_value="Abhishek is free all afternoon tomorrow.",
    ):
        result = agent_nodes.response_agent_node(state)

    assert "free all afternoon" not in result["response_text"]
    assert "Team sync" in result["response_text"]
    assert "Response Agent: citation check failed" in result["audit_trail"]
    assert result["cited_sources"] == []


def test_abstention_without_ids_is_accepted(monkeypatch):
    state = _validated_state(query="What is Abhishek's favorite food?")
    abstention = (
        "I don't have verified information about that in Abhishek's schedule or messages. "
        "I can take a message for him."
    )
    monkeypatch.setattr(agent_nodes.settings, "GEMINI_API_KEY", "fake-key")

    with patch.object(
        agent_nodes,
        "generate_gemini_voice_response",
        return_value=abstention,
    ):
        result = agent_nodes.response_agent_node(state)

    assert result["response_text"] == abstention
    assert result["sources_used"] == []
    assert result["cited_sources"] == []
    assert "Response Agent: citation check failed" not in result["audit_trail"]


def test_generate_content_called_with_low_temperature():
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text="According to his calendar, he has 'Team sync' [E1]."
    )

    with patch("google.genai.Client", return_value=mock_client):
        reply = agent_nodes.generate_gemini_voice_response(
            query="What is on his calendar?",
            evidence_summary="[E1] [Calendar Event] 'Team sync' from 10:00 to 10:30 (Status: confirmed)",
            api_key="fake-key",
        )

    assert reply == "According to his calendar, he has 'Team sync' [E1]."
    mock_client.models.generate_content.assert_called_once()
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["config"].temperature == pytest.approx(0.2)
    assert call_kwargs["config"].max_output_tokens == 150
    assert "After every fact, add the evidence id it came from in square brackets, e.g. [E1]." in call_kwargs["contents"]


def test_config_default_gemini_temperature():
    assert get_settings().GEMINI_TEMPERATURE == pytest.approx(0.2)


def test_new_agent_state_initializes_citation_fields():
    state = new_agent_state(query="test")
    assert state["evidence_refs"] == {}
    assert state["cited_sources"] == []


def test_grouped_citations_are_accepted_and_still_verified():
    refs = {"E1": {"id": "a"}, "E2": {"id": "b"}}
    ok, text, cited = agent_nodes.validate_and_strip_citations("He is busy then [E1, E2].", refs)
    assert (ok, text, len(cited)) == (True, "He is busy then.", 2)
    assert agent_nodes.validate_and_strip_citations("He is busy then [E1, E9].", refs)[0] is False
