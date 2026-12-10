"""SSO (OAuth2 / OIDC) authorization and identity linking service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import json
import logging
import secrets
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from fastapi import status
import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.user import OAuthAccount, User
from app.services.queue_svc import get_redis_client

if TYPE_CHECKING:
    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("app.services.sso_svc")

SSO_STATE_TTL_SECONDS = 600  # 10 minutes


@dataclass
class SSOUserProfile:
    """Standardized user identity payload from external OAuth2 providers."""

    provider: str
    provider_user_id: str
    email: str
    display_name: str | None = None
    avatar_url: str | None = None
    email_verified: bool = True


def get_enabled_sso_providers() -> list[str]:
    """Return list of enabled SSO providers based on configured credentials.

    Returns:
        List of provider identifiers (e.g. ['google', 'github', 'oidc']).
    """
    providers: list[str] = []
    if settings.google_client_id and settings.google_client_secret:
        providers.append("google")
    if settings.github_client_id and settings.github_client_secret:
        providers.append("github")
    if (
        settings.oidc_issuer_url
        and settings.oidc_client_id
        and settings.oidc_client_secret
    ):
        providers.append("oidc")
    return providers


async def generate_sso_authorize_url(
    provider: str, redirect_to: str = "/workspace"
) -> str:
    """Generate OAuth2 authorization URL and persist CSRF state token in Redis.

    Args:
        provider: Provider identifier ('google', 'github', 'oidc').
        redirect_to: Desired frontend destination path after authentication.

    Returns:
        Full authorization redirect URL.

    Raises:
        AppError: If provider is unconfigured or unsupported.
    """
    clean_provider = provider.strip().lower()
    callback_url = (
        f"{settings.frontend_base_url}/api/auth/sso/{clean_provider}/callback"
    )

    state = secrets.token_urlsafe(32)
    state_payload = {
        "provider": clean_provider,
        "redirect_to": redirect_to if redirect_to.startswith("/") else "/workspace",
    }

    redis_client: aioredis.Redis = get_redis_client()
    await redis_client.set(
        f"auth:sso_state:{state}",
        json.dumps(state_payload),
        ex=SSO_STATE_TTL_SECONDS,
    )

    if clean_provider == "google":
        if not settings.google_client_id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SSO_NOT_CONFIGURED,
                detail="Google SSO is not configured on this server.",
                params={"provider": "google"},
            )
        params = {
            "client_id": settings.google_client_id,
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "access_type": "online",
            "state": state,
        }
        return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"

    if clean_provider == "github":
        if not settings.github_client_id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SSO_NOT_CONFIGURED,
                detail="GitHub SSO is not configured on this server.",
                params={"provider": "github"},
            )
        params = {
            "client_id": settings.github_client_id,
            "redirect_uri": callback_url,
            "scope": "read:user user:email",
            "state": state,
        }
        return f"https://github.com/login/oauth/authorize?{urlencode(params)}"

    if clean_provider == "oidc":
        if not settings.oidc_issuer_url or not settings.oidc_client_id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SSO_NOT_CONFIGURED,
                detail="Enterprise OIDC is not configured on this server.",
                params={"provider": "oidc"},
            )
        base = settings.oidc_issuer_url.rstrip("/")
        auth_endpoint = f"{base}/protocol/openid-connect/auth"
        params = {
            "client_id": settings.oidc_client_id,
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
        }
        return f"{auth_endpoint}?{urlencode(params)}"

    raise AppError(
        status_code=status.HTTP_400_BAD_REQUEST,
        error_code=ErrorCode.SSO_UNSUPPORTED_PROVIDER,
        detail=f"Unsupported SSO provider '{provider}'.",
        params={"provider": provider},
    )


async def exchange_sso_code_for_profile(
    provider: str, code: str, callback_url: str
) -> SSOUserProfile:
    """Exchange authorization code for user profile from external provider.

    Args:
        provider: Provider identifier.
        code: Authorization code from provider redirect.
        callback_url: Redirect URI matching authorization request.

    Returns:
        SSOUserProfile with email, external ID, and profile details.

    Raises:
        AppError: If token exchange or userinfo retrieval fails.
    """
    clean_provider = provider.strip().lower()

    async with httpx.AsyncClient(timeout=15.0) as client:
        if clean_provider == "google":
            token_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": callback_url,
                    "grant_type": "authorization_code",
                },
            )
            if token_resp.status_code != 200:
                raise AppError(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    error_code=ErrorCode.SSO_TOKEN_EXCHANGE_FAILED,
                    detail=f"Failed to exchange Google token: {token_resp.text}",
                    params={"provider": "google", "status": token_resp.status_code},
                )
            access_token = token_resp.json().get("access_token")
            user_resp = await client.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            data = user_resp.json()
            return SSOUserProfile(
                provider="google",
                provider_user_id=str(data.get("id")),
                email=data.get("email", "").lower(),
                display_name=data.get("name"),
                avatar_url=data.get("picture"),
                email_verified=bool(data.get("verified_email", True)),
            )

        if clean_provider == "github":
            token_resp = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "code": code,
                    "redirect_uri": callback_url,
                },
            )
            token_data = token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise AppError(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    error_code=ErrorCode.SSO_TOKEN_EXCHANGE_FAILED,
                    detail="GitHub token exchange failed.",
                    params={"provider": "github"},
                )

            headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "AI-Photo-Studio",
            }
            user_resp = await client.get("https://api.github.com/user", headers=headers)
            user_data = user_resp.json()

            # Email may be private, fetch from /user/emails
            email = user_data.get("email")
            if not email:
                emails_resp = await client.get(
                    "https://api.github.com/user/emails", headers=headers
                )
                if emails_resp.status_code == 200:
                    for em in emails_resp.json():
                        if em.get("primary") and em.get("verified"):
                            email = em.get("email")
                            break
                        if not email:
                            email = em.get("email")

            if not email:
                raise AppError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.SSO_EMAIL_MISSING,
                    detail="GitHub did not provide a valid email address.",
                    params={"provider": "github"},
                )

            return SSOUserProfile(
                provider="github",
                provider_user_id=str(user_data.get("id")),
                email=email.lower(),
                display_name=user_data.get("name") or user_data.get("login"),
                avatar_url=user_data.get("avatar_url"),
                email_verified=True,
            )

        if clean_provider == "oidc":
            base = (settings.oidc_issuer_url or "").rstrip("/")
            token_endpoint = f"{base}/protocol/openid-connect/token"
            userinfo_endpoint = f"{base}/protocol/openid-connect/userinfo"

            token_resp = await client.post(
                token_endpoint,
                data={
                    "client_id": settings.oidc_client_id,
                    "client_secret": settings.oidc_client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": callback_url,
                },
            )
            if token_resp.status_code != 200:
                raise AppError(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    error_code=ErrorCode.SSO_TOKEN_EXCHANGE_FAILED,
                    detail="OIDC token exchange failed.",
                    params={"provider": "oidc"},
                )
            access_token = token_resp.json().get("access_token")

            user_resp = await client.get(
                userinfo_endpoint,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            data = user_resp.json()
            email = data.get("email", "").lower()
            if not email:
                raise AppError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.SSO_EMAIL_MISSING,
                    detail="OIDC identity provider did not supply an email.",
                    params={"provider": "oidc"},
                )

            return SSOUserProfile(
                provider="oidc",
                provider_user_id=str(data.get("sub")),
                email=email,
                display_name=data.get("name") or data.get("preferred_username"),
                avatar_url=data.get("picture"),
                email_verified=bool(data.get("email_verified", True)),
            )

    raise AppError(
        status_code=status.HTTP_400_BAD_REQUEST,
        error_code=ErrorCode.SSO_UNSUPPORTED_PROVIDER,
        detail=f"Unsupported provider '{provider}'.",
        params={"provider": provider},
    )


async def handle_sso_callback(
    db: AsyncSession, provider: str, code: str, state: str
) -> tuple[User, str]:
    """Validate state, exchange authorization code, and link or create User.

    Args:
        db: Database session.
        provider: SSO provider identifier.
        code: Authorization code from provider callback.
        state: CSRF state token to validate against Redis.

    Returns:
        Tuple of (authenticated_user, redirect_to_path).

    Raises:
        AppError: If state is invalid/expired or account linking fails.
    """
    clean_provider = provider.strip().lower()
    redis_client: aioredis.Redis = get_redis_client()
    state_key = f"auth:sso_state:{state}"

    state_raw = await redis_client.get(state_key)
    if not state_raw:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.SSO_STATE_INVALID,
            detail="SSO session state has expired or is invalid. Please try again.",
        )
    # One-time use: delete immediately
    await redis_client.delete(state_key)

    state_data = json.loads(state_raw)
    if state_data.get("provider") != clean_provider:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.SSO_PROVIDER_MISMATCH,
            detail="SSO provider mismatch with authorization state.",
            params={"provider": provider},
        )
    redirect_to = state_data.get("redirect_to", "/workspace")

    callback_url = (
        f"{settings.frontend_base_url}/api/auth/sso/{clean_provider}/callback"
    )
    profile = await exchange_sso_code_for_profile(clean_provider, code, callback_url)

    # 1. Search for existing OAuthAccount binding
    stmt = select(OAuthAccount).where(
        OAuthAccount.provider == clean_provider,
        OAuthAccount.provider_user_id == profile.provider_user_id,
    )
    result = await db.execute(stmt)
    oauth_acc = result.scalar_one_or_none()

    now = datetime.now(UTC)

    if oauth_acc is not None:
        user_stmt = select(User).where(User.id == oauth_acc.user_id)
        user_res = await db.execute(user_stmt)
        user = user_res.scalar_one()
        user.last_login_at = now
        if not user.display_name and profile.display_name:
            user.display_name = profile.display_name
        if not user.avatar_url and profile.avatar_url:
            user.avatar_url = profile.avatar_url
        await db.commit()
        await db.refresh(user)
        return user, redirect_to

    # 2. Check if a User with the same verified email exists
    email_stmt = select(User).where(User.email == profile.email)
    email_res = await db.execute(email_stmt)
    existing_user = email_res.scalar_one_or_none()

    if existing_user is not None:
        # Link account to existing user
        new_oauth = OAuthAccount(
            user_id=existing_user.id,
            provider=clean_provider,
            provider_user_id=profile.provider_user_id,
            provider_email=profile.email,
        )
        db.add(new_oauth)
        existing_user.email_verified = True
        existing_user.last_login_at = now
        if not existing_user.display_name and profile.display_name:
            existing_user.display_name = profile.display_name
        if not existing_user.avatar_url and profile.avatar_url:
            existing_user.avatar_url = profile.avatar_url
        await db.commit()
        await db.refresh(existing_user)
        return existing_user, redirect_to

    # 3. Create new User with OAuthAccount
    new_user = User(
        email=profile.email,
        password_hash=None,
        display_name=profile.display_name,
        avatar_url=profile.avatar_url,
        email_verified=profile.email_verified,
        last_login_at=now,
    )
    db.add(new_user)
    await db.flush()

    new_oauth = OAuthAccount(
        user_id=new_user.id,
        provider=clean_provider,
        provider_user_id=profile.provider_user_id,
        provider_email=profile.email,
    )
    db.add(new_oauth)
    await db.commit()
    await db.refresh(new_user)

    return new_user, redirect_to
