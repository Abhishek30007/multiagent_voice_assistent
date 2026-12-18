from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import personal_ai_graph
from app.agent.state import new_agent_state
from app.config import logger
from app.db import get_db
from app.routes.core import get_or_create_owner_user
from app.schemas import APIResponse, AgentQueryRequest, AgentQueryResponse

router = APIRouter()


@router.post("/query", response_model=APIResponse[AgentQueryResponse])
async def query_agent(payload: AgentQueryRequest, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_owner_user(db)
    initial_state = new_agent_state(
        query=payload.query,
        caller_phone=payload.caller_phone,
        call_id=payload.call_id,
        chat_history=payload.chat_history,
        audit_trail=[f"Session started for caller '{payload.caller_phone or 'Anonymous'}'."],
    )
    try:
        final_state = await personal_ai_graph.ainvoke(
            initial_state,
            config={"configurable": {"db_session": db, "user_id": user.id}},
        )
        return APIResponse(
            success=True,
            data=AgentQueryResponse(
                query=payload.query,
                response_text=final_state.get("response_text", ""),
                is_safe=final_state.get("is_safe", True),
                evidence_valid=final_state.get("evidence_valid", False),
                sources_used=final_state.get("sources_used", []),
                cited_sources=final_state.get("cited_sources", []),
                audit_trail=final_state.get("audit_trail", []),
            ),
        )
    except Exception as e:
        logger.error(f"Agent execution error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Agent workflow execution failed: {e}")


@router.get("/topology")
async def get_agent_topology():
    return {
        "nodes": [
            {"id": "supervisor", "name": "Supervisor Agent", "role": "Intent Classification & Attack Neutralization"},
            {"id": "gmail_agent", "name": "Gmail Retrieval Agent", "role": "Email Ground-Truth Evidence Extraction"},
            {"id": "calendar_agent", "name": "Calendar Agent", "role": "Schedule & Free/Busy Calculation"},
            {"id": "evidence_validator", "name": "Evidence Validation Agent", "role": "Anti-Hallucination & Grounding Check"},
            {"id": "safety_agent", "name": "Safety & Policy Agent", "role": "Privacy, Permissions & Disclosure Control"},
            {"id": "response_agent", "name": "Response Generation Agent", "role": "Voice-Optimized Persona Formulator"},
        ],
        "sources": ["Gmail (Primary)", "Google Calendar (Primary)"],
    }
