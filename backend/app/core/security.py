"""Security utilities for password hashing, JWT tokens, and cookie handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import bcrypt
import jwt

from app.core.config import settings

if TYPE_CHECKING:
    import uuid

    from fastapi import Response

COOKIE_NAME = "access_token"


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt.

    Args:
        password: Raw plaintext password string.

    Returns:
        Salted bcrypt hash string.
    """
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash.

    Args:
        plain_password: Plaintext password candidate.
        hashed_password: Stored bcrypt password hash.

    Returns:
        True if the password matches, False otherwise.
    """
    return bcrypt.checkpw(
        plain_password.encode("utf-8"), hashed_password.encode("utf-8")
    )


def create_access_token(
    user_id: uuid.UUID | str, expires_delta: timedelta | None = None
) -> str:
    """Create a signed JWT access token for user authentication.

    Args:
        user_id: Unique user identifier to encode in token subject.
        expires_delta: Optional custom token expiration duration.

    Returns:
        Signed JWT string.
    """
    now = datetime.now(UTC)
    if expires_delta is not None:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=settings.jwt_expire_minutes)

    payload = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> str | None:
    """Decode and validate a JWT access token.

    Args:
        token: Raw JWT string.

    Returns:
        Subject user ID string if valid, None if invalid or expired.
    """
    try:
        payload = jwt.decode(
            token, settings.secret_key, algorithms=[settings.jwt_algorithm]
        )
        sub = payload.get("sub")
        if isinstance(sub, str):
            return sub
        return None
    except jwt.PyJWTError:
        return None


def set_auth_cookie(response: Response, token: str) -> None:
    """Set an httpOnly authentication cookie on the HTTP response.

    Args:
        response: FastAPI response object to attach cookie to.
        token: Signed JWT access token.
    """
    max_age_seconds = settings.jwt_expire_minutes * 60
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=max_age_seconds,
        expires=max_age_seconds,
        httponly=True,
        secure=settings.env == "production",
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    """Clear the authentication cookie on the HTTP response.

    Args:
        response: FastAPI response object to clear cookie from.
    """
    response.delete_cookie(
        key=COOKIE_NAME,
        httponly=True,
        secure=settings.env == "production",
        samesite="lax",
        path="/",
    )
