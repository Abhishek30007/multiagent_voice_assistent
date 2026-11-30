# LangGraph ke core classes import kar rahe hain (StateGraph, START, END)
from langgraph.graph import StateGraph, START, END
# Hamari shared notebook schema (AgentState)
from app.agent.state import AgentState
# Saare individual agent nodes import kar rahe hain
from app.agent.nodes.supervisor import supervisor_node
from app.agent.nodes.gmail_agent import gmail_agent_node
from app.agent.nodes.calendar_agent import calendar_agent_node
from app.agent.nodes.evidence_validator import evidence_validation_node
from app.agent.nodes.safety_agent import safety_agent_node
from app.agent.nodes.response_agent import response_agent_node


# route_supervisor: Supervisor ke decision ke mutabiq agla rasta (node) choose karta hai
def route_supervisor(state: AgentState) -> str:
    """Conditional routing based on supervisor node output."""
    route = state.get("route", "both")
    # Agar prompt injection ya attack tha -> safety_agent par jao
    if route == "safety_block":
        return "safety_agent"
    # Agar direct greeting thi -> seedha validator/response par jao
    elif route == "direct":
        return "evidence_validator"
    # Agar sirf email dekhna hai -> gmail_agent par jao
    elif route == "gmail":
        return "gmail_agent"
    # Agar sirf calendar dekhna hai -> calendar_agent par jao
    elif route == "calendar":
        return "calendar_agent"
    # Default: dono dekhne hain toh pehle calendar_agent par jao
    else:
        return "calendar_agent"


# build_multiagent_graph: LangGraph workflow ko construct aur compile karta hai
def build_multiagent_graph():
    """Construct and compile the LangGraph workflow for the Personal AI Twin."""
    
    # StateGraph banaya jisme AgentState as data structure pass kiya
    workflow = StateGraph(AgentState)

    # 1. Graph ke andar saare worker agents (Nodes) add kiye
    workflow.add_node("supervisor", supervisor_node)
    workflow.add_node("gmail_agent", gmail_agent_node)
    workflow.add_node("calendar_agent", calendar_agent_node)
    workflow.add_node("evidence_validator", evidence_validation_node)
    workflow.add_node("safety_agent", safety_agent_node)
    workflow.add_node("response_agent", response_agent_node)

    # 2. Starting Point define kiya (Call aate hi sabse pehle supervisor chalega)
    workflow.add_edge(START, "supervisor")

    # 3. Supervisor se nikalne wale conditional raaste (edges) jode
    workflow.add_conditional_edges(
        "supervisor",
        route_supervisor,
        {
            "safety_agent": "safety_agent",
            "evidence_validator": "evidence_validator",
            "gmail_agent": "gmail_agent",
            "calendar_agent": "calendar_agent",
        },
    )

    # 4. Agar route "both" tha toh Calendar Agent ke baad Gmail Agent par jaane ka rule
    def route_after_calendar(state: AgentState) -> str:
        if state.get("needs_gmail", False) and state.get("route") == "both":
            return "gmail_agent"
        return "evidence_validator"

    workflow.add_conditional_edges(
        "calendar_agent",
        route_after_calendar,
        {
            "gmail_agent": "gmail_agent",
            "evidence_validator": "evidence_validator",
        },
    )

    # 5. Baaki pipeline sequential edges (Gmail -> Validator -> Safety -> Response -> END)
    workflow.add_edge("gmail_agent", "evidence_validator")
    workflow.add_edge("evidence_validator", "safety_agent")
    workflow.add_edge("safety_agent", "response_agent")
    workflow.add_edge("response_agent", END)

    # Compiled runnable graph return karo
    return workflow.compile()


# Compiled singleton instance (yeh poori application mein reuse hota hai)
personal_ai_graph = build_multiagent_graph()
