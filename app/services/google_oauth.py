import datetime
from typing import Optional, Tuple

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import decrypt_token, encrypt_token, get_settings, logger
from app.models import OAuthToken, User

settings = get_settings()


class GoogleOAuthManager:
    @staticmethod
    def get_flow(state: Optional[str] = None) -> Flow:
        config = {
            "web": {
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [settings.GOOGLE_REDIRECT_URI],
            }
        }
        flow = Flow.from_client_config(config, scopes=settings.GOOGLE_SCOPES, state=state)
        flow.redirect_uri = settings.GOOGLE_REDIRECT_URI
        flow.autogenerate_code_verifier = False
        return flow

    @classmethod
    def get_authorization_url(cls, state: Optional[str] = None) -> Tuple[str, str]:
        return cls.get_flow(state=state).authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )

    @classmethod
    def exchange_code_for_tokens(cls, code: str, state: Optional[str] = None) -> dict:
        flow = cls.get_flow(state=state)
        flow.fetch_token(code=code)
        c = flow.credentials
        return {
            "access_token": c.token,
            "refresh_token": c.refresh_token,
            "token_uri": c.token_uri,
            "scopes": " ".join(c.scopes) if c.scopes else "",
            "expiry": c.expiry,
        }

    @classmethod
    async def save_or_update_tokens(cls, session: AsyncSession, user: User, token_data: dict) -> OAuthToken:
        rec = (
            await session.execute(select(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google"))
        ).scalars().first()

        enc_access = encrypt_token(token_data["access_token"])
        enc_refresh = encrypt_token(token_data.get("refresh_token"))
        expiry = token_data.get("expiry")
        if expiry and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=datetime.timezone.utc)

        if rec:
            rec.encrypted_access_token = enc_access
            if enc_refresh:
                rec.encrypted_refresh_token = enc_refresh
            rec.scopes = token_data.get("scopes", "")
            rec.expires_at = expiry
            rec.token_uri = token_data.get("token_uri", "https://oauth2.googleapis.com/token")
        else:
            rec = OAuthToken(
                user_id=user.id,
                provider="google",
                encrypted_access_token=enc_access,
                encrypted_refresh_token=enc_refresh,
                scopes=token_data.get("scopes", ""),
                expires_at=expiry,
                token_uri=token_data.get("token_uri", "https://oauth2.googleapis.com/token"),
            )
            session.add(rec)

        await session.commit()
        await session.refresh(rec)
        return rec

    @classmethod
    async def get_credentials(cls, session: AsyncSession, user_id: int) -> Optional[Credentials]:
        rec = (
            await session.execute(select(OAuthToken).where(OAuthToken.user_id == user_id, OAuthToken.provider == "google"))
        ).scalars().first()
        if not rec:
            return None

        refresh_token = decrypt_token(rec.encrypted_refresh_token)
        creds = Credentials(
            token=decrypt_token(rec.encrypted_access_token),
            refresh_token=refresh_token,
            token_uri=rec.token_uri,
            client_id=settings.GOOGLE_CLIENT_ID,
            client_secret=settings.GOOGLE_CLIENT_SECRET,
            scopes=rec.scopes.split(" ") if rec.scopes else settings.GOOGLE_SCOPES,
        )

        now = datetime.datetime.now(datetime.timezone.utc)
        exp = rec.expires_at.replace(tzinfo=datetime.timezone.utc) if rec.expires_at and rec.expires_at.tzinfo is None else rec.expires_at
        if (creds.expired or (exp and exp <= now)) and refresh_token:
            try:
                logger.info(f"Refreshing Google token for user {user_id}")
                creds.refresh(Request())
                rec.encrypted_access_token = encrypt_token(creds.token)
                if creds.expiry:
                    rec.expires_at = creds.expiry.replace(tzinfo=datetime.timezone.utc) if creds.expiry.tzinfo is None else creds.expiry
                await session.commit()
            except Exception as e:
                logger.error(f"Token refresh failed: {e}")
                raise
        return creds
