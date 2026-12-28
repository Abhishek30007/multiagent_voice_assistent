from fastapi import APIRouter

from app.routes import agent, core, data, outgoing, voice

api_router = APIRouter()
api_router.include_router(core.health_router, prefix="/health", tags=["Health"])
api_router.include_router(core.auth_router, prefix="/auth", tags=["Google OAuth"])
api_router.include_router(core.sync_router, prefix="/sync", tags=["Data Ingestion & Sync"])
api_router.include_router(outgoing.router, prefix="/calls/outgoing", tags=["Outgoing Calls"])
api_router.include_router(core.calls_router, prefix="/calls", tags=["Call Management"])
api_router.include_router(core.metrics_router, prefix="/metrics", tags=["Observability & Metrics"])
api_router.include_router(data.emails_router, prefix="/emails", tags=["Emails"])
api_router.include_router(data.calendar_router, prefix="/calendar", tags=["Calendar"])
api_router.include_router(agent.router, prefix="/agent", tags=["Multi-Agent Reasoning"])
api_router.include_router(voice.router, prefix="/voice", tags=["Voice Engine"])
