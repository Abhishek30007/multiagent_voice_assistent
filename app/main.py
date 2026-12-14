from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.config import get_settings
from app.core.logger import setup_logging, logger
from app.core.database import init_db
from app.core.redis_client import close_redis_client
from app.api.v1.router import api_router

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager: sets up DB tables and teardowns connections."""
    setup_logging()
    logger.info(f"Starting {settings.APP_NAME} in {settings.APP_ENV} mode...")
    
    # Initialize database tables
    try:
        await init_db()
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")

    yield

    logger.info(f"Shutting down {settings.APP_NAME}...")
    await close_redis_client()
    logger.info("Cleanup completed.")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Personal AI Twin Phase 1: Real-time Data Ingestion Engine for Gmail and Google Calendar with PostgreSQL, Redis, and FastAPI.",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS Middleware (allowing frontend dashboard or external callers)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount API v1 router
app.include_router(api_router, prefix=settings.API_V1_STR)

# Also expose direct root-level /auth/google/callback for Google OAuth redirect
from app.api.v1.endpoints.auth import google_auth_callback
app.get("/auth/google/callback", tags=["Google OAuth"])(google_auth_callback)


@app.get("/api", tags=["Root"])
async def api_info():
    return {
        "app": settings.APP_NAME,
        "version": "1.0.0",
        "phase": "Phase 1 - Data Ingestion, PostgreSQL, Redis, FastAPI, Gmail & Calendar Integration",
        "docs": "/docs",
        "api_v1": settings.API_V1_STR,
    }


# In the deployed image the built React dashboard is served from the same
# origin, so its relative /api/v1 calls reach this backend without CORS or a proxy.
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if settings.SERVE_FRONTEND and (FRONTEND_DIST / "index.html").exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="dashboard")
else:
    @app.get("/", tags=["Root"])
    async def root():
        return await api_info()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
