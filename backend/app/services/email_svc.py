"""Email sending and OTP verification service backed by Redis."""

from __future__ import annotations

from abc import ABC, abstractmethod
from email.message import EmailMessage
import logging
import secrets
from typing import TYPE_CHECKING, cast

from fastapi import status
import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.queue_svc import get_cache_redis_client as get_redis_client

if TYPE_CHECKING:
    from collections.abc import Awaitable

    import redis.asyncio as aioredis

logger = logging.getLogger("app.services.email_svc")

OTP_TTL_SECONDS = 300  # 5 minutes
OTP_COOLDOWN_SECONDS = 60  # 60 seconds
OTP_IP_RATE_WINDOW_SECONDS = 3600  # 1 hour
OTP_IP_RATE_LIMIT = 20
MAX_OTP_ATTEMPTS = 5

OTP_IP_RATE_LUA = """
local count = redis.call("INCR", KEYS[1])
if count == 1 or redis.call("TTL", KEYS[1]) < 0 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
return count
"""


class BaseEmailSender(ABC):
    """Abstract interface for transactional email senders."""

    @abstractmethod
    async def send_otp_email(self, to_email: str, code: str, purpose: str) -> None:
        """Send an OTP verification email to the recipient.

        Args:
            to_email: Target recipient email address.
            code: 6-digit verification code string.
            purpose: Verification purpose (register, login, reset_password).

        Raises:
            Exception: If sending fails.
        """


class ConsoleEmailSender(BaseEmailSender):
    """Development email sender printing verification codes to logs/console."""

    def __init__(self) -> None:
        """Initialize console email sender and store last sent code for testing."""
        self.last_code: str | None = None
        self.last_email: str | None = None
        self.last_purpose: str | None = None

    async def send_otp_email(self, to_email: str, code: str, purpose: str) -> None:
        """Record and log verification code to console.

        Args:
            to_email: Target recipient email address.
            code: 6-digit verification code string.
            purpose: Verification purpose.
        """
        self.last_code = code
        self.last_email = to_email
        self.last_purpose = purpose
        logger.info(
            "==================================================\n"
            "[ConsoleEmail] To: %s | Purpose: %s | Code: %s\n"
            "==================================================",
            to_email,
            purpose,
            code,
        )


class SmtpEmailSender(BaseEmailSender):
    """SMTP email sender using aiosmtplib."""

    async def send_otp_email(self, to_email: str, code: str, purpose: str) -> None:
        """Send verification email via SMTP protocol.

        Args:
            to_email: Target recipient email address.
            code: 6-digit verification code string.
            purpose: Verification purpose.

        Raises:
            AppError: If SMTP configuration is missing or dispatch fails.
        """
        import aiosmtplib

        if not settings.smtp_host:
            raise AppError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                error_code=ErrorCode.EMAIL_SMTP_NOT_CONFIGURED,
                detail="SMTP host is not configured.",
            )

        message = EmailMessage()
        message["From"] = settings.email_from
        message["To"] = to_email
        message["Subject"] = f"Your verification code: {code} - AI Photo Studio"
        message.set_content(
            f"Hello,\n\n"
            f"Your verification code for {purpose} is: {code}\n"
            f"This code will expire in 5 minutes.\n\n"
            f"If you did not request this, please ignore this email.\n"
        )

        await aiosmtplib.send(
            message,
            hostname=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_user,
            password=settings.smtp_password,
            start_tls=settings.smtp_port == 587,
        )


class ResendHttpEmailSender(BaseEmailSender):
    """REST API email sender using Resend service."""

    async def send_otp_email(self, to_email: str, code: str, purpose: str) -> None:
        """Send verification email via Resend HTTP API.

        Args:
            to_email: Target recipient email address.
            code: 6-digit verification code string.
            purpose: Verification purpose.

        Raises:
            AppError: If Resend API key is missing or request fails.
        """
        if not settings.resend_api_key:
            raise AppError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                error_code=ErrorCode.EMAIL_RESEND_NOT_CONFIGURED,
                detail="Resend API key is not configured.",
            )

        html_content = (
            "<div style='font-family:-apple-system,BlinkMacSystemFont,sans-serif;"
            "padding:24px;background:#0F0F12;color:#FFFFFF;border-radius:12px;'>"
            "<h2 style='margin-top:0;'>AI Photo Studio</h2>"
            f"<p style='color:#A1A1AA;'>Your code for <b>{purpose}</b> is:</p>"
            f"<div style='font-size:32px;font-weight:bold;letter-spacing:6px;"
            f"color:#0071E3;margin:20px 0;'>{code}</div>"
            "<p style='color:#71717A;font-size:12px;'>Valid for 5 minutes.</p>"
            "</div>"
        )
        payload = {
            "from": settings.email_from,
            "to": [to_email],
            "subject": f"Your verification code: {code} - AI Photo Studio",
            "html": html_content,
        }

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {settings.resend_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code >= 400:
                logger.error("Resend API error: %s", resp.text)
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    error_code=ErrorCode.EMAIL_DISPATCH_FAILED,
                    detail=f"Failed to dispatch email via Resend: {resp.text}",
                    params={"provider": "resend", "status": resp.status_code},
                )


_email_sender_instance: BaseEmailSender | None = None


def get_email_sender() -> BaseEmailSender:
    """Retrieve or construct the configured email sender singleton.

    Returns:
        Active BaseEmailSender implementation.
    """
    global _email_sender_instance
    if _email_sender_instance is None:
        if settings.email_provider == "smtp":
            _email_sender_instance = SmtpEmailSender()
        elif settings.email_provider == "resend":
            _email_sender_instance = ResendHttpEmailSender()
        else:
            _email_sender_instance = ConsoleEmailSender()
    return _email_sender_instance


def set_email_sender(sender: BaseEmailSender) -> None:
    """Override email sender instance for tests.

    Args:
        sender: Custom BaseEmailSender implementation.
    """
    global _email_sender_instance
    _email_sender_instance = sender


def generate_otp_code() -> str:
    """Generate a cryptographically secure 6-digit numeric string.

    Returns:
        6-digit zero-padded numeric string.
    """
    return f"{secrets.randbelow(1_000_000):06d}"


async def send_otp(
    email: str, purpose: str, client_ip: str | None = None
) -> tuple[str, int]:
    """Generate, persist, and dispatch a 6-digit verification code.

    Args:
        email: Recipient email address.
        purpose: Action purpose (register, login, reset_password).
        client_ip: Optional client IP address for rate limiting.

    Returns:
        Tuple of (generated_code, cooldown_seconds).

    Raises:
        AppError: If cooldown active or rate limit exceeded.
    """
    redis_client: aioredis.Redis = get_redis_client()
    clean_email = email.strip().lower()

    # 1. Check cooldown
    cooldown_key = f"auth:otp_cooldown:{clean_email}"
    ttl: int = await redis_client.ttl(cooldown_key)
    if ttl > 0:
        raise AppError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_code=ErrorCode.OTP_RATE_LIMITED,
            detail=f"Please wait {ttl} seconds before requesting a new code.",
            params={"seconds": ttl},
        )

    # 2. Check IP rate limit atomically via Redis Lua INCR + EXPIRE
    if client_ip:
        ip_key = f"auth:otp_rate:{client_ip}"
        eval_fn = getattr(redis_client, "eval", None)
        if callable(eval_fn):
            count = int(
                await cast(
                    "Awaitable[int]",
                    redis_client.eval(
                        OTP_IP_RATE_LUA, 1, ip_key, str(OTP_IP_RATE_WINDOW_SECONDS)
                    ),
                )
            )
        else:
            count = int(await redis_client.incr(ip_key))
            if count == 1:
                await redis_client.expire(ip_key, OTP_IP_RATE_WINDOW_SECONDS)
        if count > OTP_IP_RATE_LIMIT:
            raise AppError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                error_code=ErrorCode.OTP_IP_RATE_LIMITED,
                detail="Too many requests from this IP. Please try again later.",
            )

    code = generate_otp_code()
    otp_key = f"auth:otp:{purpose}:{clean_email}"
    attempts_key = f"auth:otp_attempts:{clean_email}"

    await redis_client.set(otp_key, code, ex=OTP_TTL_SECONDS)
    await redis_client.set(cooldown_key, "1", ex=OTP_COOLDOWN_SECONDS)
    await redis_client.delete(attempts_key)

    sender = get_email_sender()
    await sender.send_otp_email(clean_email, code, purpose)

    return code, OTP_COOLDOWN_SECONDS


async def verify_otp(email: str, purpose: str, code: str) -> bool:
    """Verify submitted OTP code against Redis storage.

    Args:
        email: User email address.
        purpose: Action purpose (register, login, reset_password).
        code: Submitted 6-digit code.

    Returns:
        True if valid.

    Raises:
        AppError: If code expired, invalid, or max attempts exceeded.
    """
    redis_client: aioredis.Redis = get_redis_client()
    clean_email = email.strip().lower()
    otp_key = f"auth:otp:{purpose}:{clean_email}"
    attempts_key = f"auth:otp_attempts:{clean_email}"

    attempts = await redis_client.incr(attempts_key)
    await redis_client.expire(attempts_key, OTP_TTL_SECONDS)

    if attempts > MAX_OTP_ATTEMPTS:
        await redis_client.delete(otp_key)
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.OTP_ATTEMPTS_EXHAUSTED,
            detail="Too many failed attempts. This code has been invalidated.",
        )

    stored_code = await redis_client.get(otp_key)
    if not stored_code:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.OTP_EXPIRED,
            detail="Verification code has expired or was not requested.",
        )

    if stored_code.strip() != code.strip():
        remaining = MAX_OTP_ATTEMPTS - attempts
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.OTP_INVALID,
            detail=f"Invalid verification code. {remaining} attempt(s) remaining.",
            params={"remaining": remaining},
        )

    # Verification successful: clean up
    await redis_client.delete(otp_key)
    await redis_client.delete(attempts_key)
    return True
