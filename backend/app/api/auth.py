"""Authentication API endpoints and session dependencies."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import inspect
from typing import TYPE_CHECKING, cast
import uuid

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session_factory, get_db_session
from app.core.errors import AppError, ErrorCode
from app.core.security import (
    COOKIE_NAME,
    clear_auth_cookie,
    create_access_token,
    decode_access_token,
    hash_password,
    set_auth_cookie,
    verify_password,
)
from app.models.user import User
from app.schemas.auth import (
    ApiTokenResponse,
    CreateTokenRequest,
    CreateTokenResponse,
    DemoLoginStatusResponse,
    MessageResponse,
    PasswordResetRequest,
    SendOtpRequest,
    SendOtpResponse,
    SSOAuthorizeResponse,
    SSOProvidersResponse,
    UpdateProfileRequest,
    UserLoginRequest,
    UserOtpLoginRequest,
    UserRegisterRequest,
    UserResponse,
)
from app.schemas.errors import ERROR_RESPONSES
from app.services.email_svc import send_otp, verify_otp
from app.services.sso_svc import (
    generate_sso_authorize_url,
    get_enabled_sso_providers,
    handle_sso_callback,
)
from app.services.token_svc import (
    authenticate_token,
    cache_user,
    get_cached_user,
    invalidate_pat_cache,
    invalidate_user_auth_cache,
    issue_token,
    list_tokens,
    revoke_token_with_hash,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

router = APIRouter(prefix="/auth", tags=["auth"], responses=ERROR_RESPONSES)


@asynccontextmanager
async def _open_auth_short_db_session(
    request: Request,
) -> AsyncGenerator[AsyncSession]:
    """Open a short-lived DB session for auth lookup while honoring test overrides.

    Args:
        request: Active HTTP request whose app overrides should be honored.

    Yields:
        An active async SQLAlchemy session.
    """
    override = request.app.dependency_overrides.get(get_db_session)
    if override is not None:
        if inspect.isasyncgenfunction(override):
            gen = override()
            try:
                db = await gen.__anext__()
                yield cast("AsyncSession", db)
            finally:
                await gen.aclose()
            return
        result = override()
        if inspect.isawaitable(result):
            result = await result
        yield cast("AsyncSession", result)
        return

    async with async_session_factory() as db:
        yield db


async def load_user_from_request(request: Request, db: AsyncSession) -> User:
    """Resolve the authenticated user from a session cookie or bearer token.

    Cookie JWTs are checked first; when no cookie is present, an
    ``Authorization: Bearer <PAT>`` header is accepted for external clients.

    Args:
        request: FastAPI HTTP request containing cookies or an auth header.
        db: Database session to load the user with.

    Returns:
        The authenticated User entity.

    Raises:
        AppError: If credentials are missing, invalid, or the user is inactive.
    """
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        authorization = request.headers.get("Authorization", "")
        scheme, _, raw_token = authorization.partition(" ")
        if scheme.lower() == "bearer" and raw_token.strip():
            pat_user = await authenticate_token(db, raw_token.strip())
            if pat_user is not None:
                return pat_user
            raise AppError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                error_code=ErrorCode.AUTH_INVALID_TOKEN,
                detail="Invalid or revoked personal access token",
            )
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=ErrorCode.AUTH_REQUIRED,
            detail="Authentication required",
        )

    user_id_str = decode_access_token(token)
    if not user_id_str:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=ErrorCode.AUTH_INVALID_TOKEN,
            detail="Invalid or expired session token",
        )

    try:
        user_uuid = uuid.UUID(user_id_str)
    except ValueError:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=ErrorCode.AUTH_MALFORMED_TOKEN,
            detail="Malformed session subject",
        ) from None

    cached_user = await get_cached_user(user_uuid)
    if cached_user is not None:
        return cached_user

    user = await db.get(User, user_uuid)
    if user is None or user.is_active is False:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=ErrorCode.AUTH_USER_MISSING,
            detail="User account no longer exists",
        )

    await cache_user(user)
    return user


async def get_current_user(request: Request) -> User:
    """Retrieve and validate the authenticated user without holding a DB tx.

    Resolves cached JWT users directly from Cache Redis with zero DB session
    checkouts. On cache miss or PAT authentication, opens a short-lived DB
    session and releases it immediately before the route handler executes.

    Args:
        request: FastAPI HTTP request containing cookies or a Bearer PAT header.

    Returns:
        The authenticated User entity.
    """
    token = request.cookies.get(COOKIE_NAME)
    if token:
        user_id_str = decode_access_token(token)
        if user_id_str:
            try:
                user_uuid = uuid.UUID(user_id_str)
            except ValueError:
                user_uuid = None
            if user_uuid is not None:
                cached_user = await get_cached_user(user_uuid)
                if cached_user is not None:
                    return cached_user

    async with _open_auth_short_db_session(request) as db:
        user = await load_user_from_request(request, db)
        if db.in_transaction():
            await db.commit()
        return user


@router.post(
    "/send-code",
    response_model=SendOtpResponse,
    summary="Send a 6-digit email verification code",
)
async def send_verification_code(
    payload: SendOtpRequest,
    request: Request,
    response: Response,
) -> SendOtpResponse:
    """Generate and dispatch an email verification code with cooldown.

    Args:
        payload: Email and purpose payload.
        request: FastAPI HTTP request for client IP rate limiting.
        response: FastAPI response for debug headers.

    Returns:
        SendOtpResponse with cooldown remaining.
    """
    client_ip = request.client.host if request.client else None
    code, cooldown = await send_otp(payload.email, payload.purpose, client_ip)

    if settings.debug:
        response.headers["X-Debug-OTP"] = code

    return SendOtpResponse(
        message=f"Verification code sent to {payload.email}",
        cooldown_seconds=cooldown,
    )


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
async def register(
    payload: UserRegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Register a new user account and set authentication cookie.

    Args:
        payload: Registration credentials containing email, password, and optional OTP.
        response: FastAPI response for cookie attachment.
        db: Database session dependency.

    Returns:
        Created user record.

    Raises:
        AppError: If the email address is already registered or OTP is invalid.
    """
    clean_email = payload.email.strip().lower()

    if payload.otp_code:
        await verify_otp(clean_email, "register", payload.otp_code)

    existing_user_query = select(User).where(User.email == clean_email)
    result = await db.execute(existing_user_query)
    if result.scalar_one_or_none() is not None:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.AUTH_EMAIL_TAKEN,
            detail="An account with this email already exists",
        )

    hashed_pw = await asyncio.to_thread(hash_password, payload.password)
    user = User(
        email=clean_email,
        password_hash=hashed_pw,
        display_name=payload.display_name,
        email_verified=bool(payload.otp_code),
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    token = create_access_token(user.id)
    set_auth_cookie(response, token)
    return user


@router.post(
    "/login",
    response_model=UserResponse,
    summary="Log into existing user account with password",
)
async def login(
    payload: UserLoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Authenticate user credentials and set session cookie.

    Args:
        payload: Login credentials containing email and password.
        response: FastAPI response for cookie attachment.
        db: Database session dependency.

    Returns:
        Authenticated user record.

    Raises:
        AppError: If credentials are invalid.
    """
    clean_email = payload.email.strip().lower()
    query = select(User).where(User.email == clean_email)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    password_valid = (
        user is not None
        and bool(user.password_hash)
        and await asyncio.to_thread(
            verify_password, payload.password, user.password_hash
        )
    )
    if user is None or not password_valid:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=ErrorCode.AUTH_INVALID_CREDENTIALS,
            detail="Invalid email or password",
        )

    user.last_login_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)

    token = create_access_token(user.id)
    set_auth_cookie(response, token)
    return user


@router.post(
    "/login/otp",
    response_model=UserResponse,
    summary="Passwordless login with email verification code",
)
async def login_with_otp(
    payload: UserOtpLoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Authenticate or auto-register using a valid email verification code.

    Args:
        payload: Email and 6-digit OTP code.
        response: FastAPI response for cookie attachment.
        db: Database session dependency.

    Returns:
        Authenticated or newly registered user record.
    """
    clean_email = payload.email.strip().lower()
    await verify_otp(clean_email, "login", payload.otp_code)

    query = select(User).where(User.email == clean_email)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    now = datetime.now(UTC)
    if user is None:
        user = User(
            email=clean_email,
            password_hash=None,
            email_verified=True,
            last_login_at=now,
        )
        db.add(user)
    else:
        user.email_verified = True
        user.last_login_at = now

    await db.commit()
    await db.refresh(user)

    token = create_access_token(user.id)
    set_auth_cookie(response, token)
    return user


@router.post(
    "/password/reset",
    response_model=MessageResponse,
    summary="Reset account password using verified email OTP",
)
async def reset_password(
    payload: PasswordResetRequest,
    db: AsyncSession = Depends(get_db_session),
) -> MessageResponse:
    """Reset password for account after validating email OTP.

    Args:
        payload: Email, OTP code, and new password.
        db: Database session dependency.

    Returns:
        Confirmation message.

    Raises:
        AppError: If user not found or code invalid.
    """
    clean_email = payload.email.strip().lower()
    await verify_otp(clean_email, "reset_password", payload.otp_code)

    query = select(User).where(User.email == clean_email)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    if user is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.AUTH_USER_NOT_FOUND,
            detail="User account not found.",
        )

    user.password_hash = await asyncio.to_thread(hash_password, payload.new_password)
    user.email_verified = True
    await db.commit()
    await invalidate_user_auth_cache(user.id)

    return MessageResponse(message="Password reset successfully.")


@router.get(
    "/sso/providers",
    response_model=SSOProvidersResponse,
    summary="List currently configured SSO identity providers",
)
async def list_sso_providers() -> SSOProvidersResponse:
    """Return active SSO channels (Google, GitHub, OIDC).

    Returns:
        SSOProvidersResponse with list of provider identifiers.
    """
    return SSOProvidersResponse(providers=get_enabled_sso_providers())


@router.get(
    "/sso/{provider}/authorize",
    response_model=SSOAuthorizeResponse,
    summary="Generate OAuth2 redirect authorization URL",
)
async def authorize_sso(
    provider: str,
    redirect_to: str = "/workspace",
) -> SSOAuthorizeResponse:
    """Generate external OAuth2 authorization URL with Redis-persisted state.

    Args:
        provider: Provider identifier ('google', 'github', 'oidc').
        redirect_to: Desired frontend destination after callback.

    Returns:
        SSOAuthorizeResponse with authorize_url.
    """
    url = await generate_sso_authorize_url(provider, redirect_to)
    return SSOAuthorizeResponse(authorize_url=url)


@router.get(
    "/sso/{provider}/callback",
    summary="Process external OAuth2 SSO callback and redirect",
)
async def callback_sso(
    provider: str,
    code: str,
    state: str,
    db: AsyncSession = Depends(get_db_session),
) -> RedirectResponse:
    """Process OAuth2 authorization code callback, bind account, and set cookie.

    Args:
        provider: Provider identifier.
        code: Authorization code from provider.
        state: State token for CSRF verification.
        db: Database session dependency.

    Returns:
        HTTP 302 RedirectResponse to frontend destination.
    """
    user, redirect_to = await handle_sso_callback(db, provider, code, state)

    token = create_access_token(user.id)
    dest_url = f"{settings.frontend_base_url}{redirect_to}"
    resp = RedirectResponse(url=dest_url, status_code=status.HTTP_302_FOUND)
    set_auth_cookie(resp, token)
    return resp


@router.get(
    "/demo/status",
    response_model=DemoLoginStatusResponse,
    summary="Check whether opt-in one-click demo login is enabled",
)
async def get_demo_login_status() -> DemoLoginStatusResponse:
    """Return whether the server allows one-click demo sign-in.

    Returns:
        DemoLoginStatusResponse indicating demo login availability.
    """
    return DemoLoginStatusResponse(enabled=settings.demo_login_enabled)


@router.post(
    "/demo/login",
    response_model=UserResponse,
    summary="Sign in with the configured opt-in demo account",
)
async def login_demo(
    response: Response,
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Authenticate as the configured demo account when DEMO_LOGIN_ENABLED is true.

    Args:
        response: FastAPI response used to attach the httpOnly session cookie.
        db: Database session dependency.

    Returns:
        Authenticated demo User entity.

    Raises:
        AppError: If demo login is disabled on the server.
    """
    if not settings.demo_login_enabled:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            error_code=ErrorCode.AUTH_DEMO_DISABLED,
            detail="Demo login is disabled on this server.",
        )

    clean_email = settings.demo_user_email.strip().lower()
    result = await db.execute(select(User).where(User.email == clean_email))
    user = result.scalar_one_or_none()
    now = datetime.now(UTC)

    if user is None:
        user = User(
            email=clean_email,
            password_hash=None,
            display_name=settings.demo_user_display_name,
            email_verified=True,
            is_active=True,
            last_login_at=now,
        )
        db.add(user)
    else:
        user.is_active = True
        user.email_verified = True
        user.last_login_at = now

    await db.commit()
    await db.refresh(user)

    token = create_access_token(user.id)
    set_auth_cookie(response, token)
    return user


@router.patch(
    "/me",
    response_model=UserResponse,
    summary="Update authenticated user profile or password",
)
async def update_me(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Update profile attributes or password for current user.

    Args:
        payload: Optional display_name, avatar_url, or new password.
        current_user: Authenticated user from session.
        db: Database session dependency.

    Returns:
        Updated User entity.

    Raises:
        AppError: If the user account no longer exists or is inactive.
    """
    db_user = await db.get(User, current_user.id)
    if db_user is None or db_user.is_active is False:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=ErrorCode.AUTH_USER_MISSING,
            detail="User account no longer exists",
        )

    if payload.display_name is not None:
        db_user.display_name = payload.display_name
    if payload.avatar_url is not None:
        db_user.avatar_url = payload.avatar_url
    if payload.password is not None:
        db_user.password_hash = await asyncio.to_thread(hash_password, payload.password)

    await db.commit()
    await db.refresh(db_user)
    await invalidate_user_auth_cache(db_user.id)
    return db_user


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Log out of current session",
)
async def logout(response: Response) -> MessageResponse:
    """Clear authentication session cookie.

    Args:
        response: FastAPI response to clear cookie.

    Returns:
        Confirmation message.
    """
    clear_auth_cookie(response)
    return MessageResponse(message="Successfully logged out")


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current authenticated user identity",
)
async def get_me(current_user: User = Depends(get_current_user)) -> User:
    """Return identity profile of the currently authenticated user.

    Args:
        current_user: Authenticated user injected from session dependency.

    Returns:
        User identity model.
    """
    return current_user


@router.post(
    "/tokens",
    response_model=CreateTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Issue a personal access token for external MCP/API clients",
)
async def create_personal_access_token(
    payload: CreateTokenRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> CreateTokenResponse:
    """Create a personal access token and return its plaintext once.

    Args:
        payload: Token label.
        current_user: Authenticated token owner.
        db: Database session.

    Returns:
        Token metadata plus the one-time plaintext token.
    """
    token, raw_token = await issue_token(db, current_user.id, payload.name)
    await db.commit()
    return CreateTokenResponse(
        id=token.id,
        name=token.name,
        token_prefix=token.token_prefix,
        created_at=token.created_at,
        last_used_at=token.last_used_at,
        revoked_at=token.revoked_at,
        token=raw_token,
    )


@router.get(
    "/tokens",
    response_model=list[ApiTokenResponse],
    summary="List active personal access tokens",
)
async def list_access_tokens(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[ApiTokenResponse]:
    """Return non-revoked tokens owned by the current user.

    Args:
        current_user: Authenticated token owner.
        db: Database session.

    Returns:
        Token metadata, newest first, without plaintext values.
    """
    tokens = await list_tokens(db, current_user.id)
    return [ApiTokenResponse.model_validate(token) for token in tokens]


@router.delete(
    "/tokens/{token_id}",
    response_model=MessageResponse,
    summary="Revoke a personal access token",
)
async def revoke_access_token(
    token_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> MessageResponse:
    """Revoke one token so it immediately stops authenticating.

    Args:
        token_id: Token UUID to revoke.
        current_user: Authenticated token owner.
        db: Database session.

    Returns:
        Confirmation message.

    Raises:
        AppError: If the token is missing, revoked, or owned by another user.
    """
    token_hash = await revoke_token_with_hash(db, current_user.id, token_id)
    if token_hash is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.AUTH_TOKEN_NOT_FOUND,
            detail="Personal access token not found or already revoked",
        )
    await db.commit()
    await invalidate_pat_cache(token_hash)
    return MessageResponse(message="Personal access token revoked")
