from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import get_settings, logger, setup_logging
from app.db import AsyncSessionLocal, close_redis_client, init_db
from app.routes import api_router
from app.routes.core import google_auth_callback
from app.services.profile import load_profile

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    try:
        await init_db()
    except Exception as e:
        logger.error(f"DB init failed: {e}")
    try:
        async with AsyncSessionLocal() as session:
            await load_profile(session)
    except Exception as e:
        logger.error(f"Resume and portfolio facts could not be loaded: {e}")
    yield
    await close_redis_client()


app = FastAPI(title=settings.APP_NAME, version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[settings.FRONTEND_URL], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(api_router, prefix=settings.API_V1_STR)
app.get("/auth/google/callback", tags=["Google OAuth"])(google_auth_callback)


@app.get("/api", tags=["Root"])
async def api_info():
    return {"app": settings.APP_NAME, "version": "1.0.0", "docs": "/docs", "api_v1": settings.API_V1_STR}


FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if settings.SERVE_FRONTEND and (FRONTEND_DIST / "index.html").exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="dashboard")
else:
    @app.get("/", tags=["Root"])
    async def root():
        return await api_info()
