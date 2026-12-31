from langgraph.graph import END, START, StateGraph

from app.agent.nodes import (
    calendar_agent_node,
    evidence_validation_node,
    gmail_agent_node,
    profile_agent_node,
    response_agent_node,
    safety_agent_node,
    supervisor_node,
)
from app.agent.state import AgentState


def route_supervisor(state: AgentState) -> str:
    # The resume and portfolio are looked at first, and the usual route follows if they don't answer it
    if state.get("route") in ("safety_block", "message", "small_talk"):
        return after_profile(state)
    return "profile_agent"


def after_profile(state: AgentState) -> str:
    return {
        "safety_block": "safety_agent",
        "profile": "evidence_validator",
        "direct": "evidence_validator",
        "message": "response_agent",
        "small_talk": "response_agent",
        "who_is_he": "response_agent",
        "gmail": "gmail_agent",
        "calendar": "calendar_agent",
    }.get(state.get("route"), "calendar_agent")


def build_multiagent_graph():
    wf = StateGraph(AgentState)
    wf.add_node("supervisor", supervisor_node)
    wf.add_node("profile_agent", profile_agent_node)
    wf.add_node("gmail_agent", gmail_agent_node)
    wf.add_node("calendar_agent", calendar_agent_node)
    wf.add_node("evidence_validator", evidence_validation_node)
    wf.add_node("safety_agent", safety_agent_node)
    wf.add_node("response_agent", response_agent_node)

    wf.add_edge(START, "supervisor")
    wf.add_conditional_edges(
        "supervisor",
        route_supervisor,
        ["safety_agent", "profile_agent", "response_agent"],
    )
    wf.add_conditional_edges(
        "profile_agent",
        after_profile,
        ["evidence_validator", "gmail_agent", "calendar_agent", "response_agent"],
    )
    wf.add_conditional_edges(
        "calendar_agent",
        lambda s: "gmail_agent" if (s.get("needs_gmail") and s.get("route") == "both") else "evidence_validator",
        {"gmail_agent": "gmail_agent", "evidence_validator": "evidence_validator"},
    )
    wf.add_edge("gmail_agent", "evidence_validator")
    wf.add_edge("evidence_validator", "safety_agent")
    wf.add_edge("safety_agent", "response_agent")
    wf.add_edge("response_agent", END)
    return wf.compile()


personal_ai_graph = build_multiagent_graph()
