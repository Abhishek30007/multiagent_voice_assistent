import base64
import hashlib
import logging
import sys
from functools import lru_cache
from typing import List

from cryptography.fernet import Fernet
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "Personal AI Twin"
    APP_ENV: str = "development"
    DEBUG: bool = True
    API_V1_STR: str = "/api/v1"
    SECRET_KEY: str = "temporary-secret-key-for-development-change-in-production-32chars"
    TOKEN_ENCRYPTION_KEY: str = Field(default="D7h2k9S8z1M3v0B2L5p8W4x1Q7r6E3t8Y9u4I1o0P2s=")

    OWNER_NAME: str = "Abhishek"
    OWNER_EMAIL: str = "abhishekkumarsaw414@gmail.com"
    OWNER_TIMEZONE: str = "Asia/Kolkata"

    DATABASE_URL: str = "sqlite+aiosqlite:///./personal_ai_twin.db"
    DATABASE_SYNC_URL: str = "sqlite:///./personal_ai_twin.db"
    FRONTEND_URL: str = "http://localhost:3000"
    SERVE_FRONTEND: bool = False
    REDIS_URL: str = "redis://localhost:6379/0"

    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://localhost:8000/auth/google/callback"
    GOOGLE_SCOPES: List[str] = [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/userinfo.profile",
        "openid",
    ]

    GEMINI_API_KEY: str = ""
    GEMINI_TEMPERATURE: float = 0.2
    DEEPGRAM_API_KEY: str = ""
    CARTESIA_API_KEY: str = ""
    LIVEKIT_API_KEY: str = ""
    LIVEKIT_API_SECRET: str = ""
    LIVEKIT_URL: str = "wss://livekit.example.com"

    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    OWNER_PHONE: str = ""

    GMAIL_MAX_RESULTS_PER_PAGE: int = 100
    GMAIL_INITIAL_SYNC_DAYS: int = 30
    CALENDAR_SYNC_DAYS_PAST: int = 30
    CALENDAR_SYNC_DAYS_FUTURE: int = 90
    SYNC_LOCK_TIMEOUT_SECONDS: int = 600
    AUTO_SYNC_INTERVAL_MINUTES: int = 15

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


# Logging
logger = logging.getLogger("personal_ai_twin")


def setup_logging() -> None:
    level = logging.DEBUG if get_settings().DEBUG else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s (%(filename)s:%(lineno)d): %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )
    for noisy in ("googleapiclient.discovery_cache", "urllib3", "asyncio", "aiosqlite"):
        logging.getLogger(noisy).setLevel(logging.ERROR if noisy == "googleapiclient.discovery_cache" else logging.WARNING)


# OAuth token encryption (Fernet; invalid key ho toh SHA-256 se derive karte hain)
def _fernet() -> Fernet:
    raw = get_settings().TOKEN_ENCRYPTION_KEY.strip().encode()
    try:
        return Fernet(raw)
    except Exception:
        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))


def encrypt_token(plain_text: str | None) -> str | None:
    return _fernet().encrypt(plain_text.encode("utf-8")).decode("utf-8") if plain_text else None


def decrypt_token(cipher_text: str | None) -> str | None:
    if not cipher_text:
        return None
    try:
        return _fernet().decrypt(cipher_text.encode("utf-8")).decode("utf-8")
    except Exception as e:
        raise ValueError(f"Failed to decrypt stored token: {e}") from e
