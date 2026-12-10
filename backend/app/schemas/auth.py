"""Authentication request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SendOtpRequest(BaseModel):
    """Payload for requesting an email verification code."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255, description="User email address")
    purpose: Literal["register", "login", "reset_password"] = Field(
        default="register",
        description="Verification code purpose (register, login, reset_password)",
    )


class SendOtpResponse(BaseModel):
    """Response returned upon dispatching an OTP code."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(description="Confirmation message")
    cooldown_seconds: int = Field(
        default=60, description="Remaining seconds before requesting a new code"
    )


class UserRegisterRequest(BaseModel):
    """Payload for user account registration."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255, description="User email address")
    password: str = Field(
        min_length=6, max_length=128, description="Plaintext password"
    )
    otp_code: str | None = Field(
        default=None, description="Optional 6-digit email verification code"
    )
    display_name: str | None = Field(
        default=None, max_length=100, description="Optional display nickname"
    )


class UserLoginRequest(BaseModel):
    """Payload for user login credentials."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(description="User email address")
    password: str = Field(description="Plaintext password")


class UserOtpLoginRequest(BaseModel):
    """Payload for passwordless email OTP authentication."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255, description="User email address")
    otp_code: str = Field(
        min_length=6, max_length=6, description="6-digit verification code"
    )


class PasswordResetRequest(BaseModel):
    """Payload for resetting password via email OTP."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255, description="User email address")
    otp_code: str = Field(
        min_length=6, max_length=6, description="6-digit verification code"
    )
    new_password: str = Field(
        min_length=6, max_length=128, description="New plaintext password"
    )


class SSOProvidersResponse(BaseModel):
    """List of active external SSO providers."""

    model_config = ConfigDict(extra="forbid")

    providers: list[str] = Field(description="List of enabled SSO provider identifiers")


class SSOAuthorizeResponse(BaseModel):
    """Redirect URL response for starting OAuth2 authentication flow."""

    model_config = ConfigDict(extra="forbid")

    authorize_url: str = Field(description="External OAuth2 provider authorization URL")


class DemoLoginStatusResponse(BaseModel):
    """Availability status of the opt-in demo login flow."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(description="Whether one-click demo login is enabled")


class UpdateProfileRequest(BaseModel):
    """Payload for updating user profile or password."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(
        default=None, max_length=100, description="User display name"
    )
    avatar_url: str | None = Field(
        default=None, max_length=512, description="User avatar image URL"
    )
    password: str | None = Field(
        default=None, min_length=6, max_length=128, description="New password"
    )


class UserResponse(BaseModel):
    """Public user identity information."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique user UUID")
    email: str = Field(description="User email address")
    display_name: str | None = Field(default=None, description="User display nickname")
    avatar_url: str | None = Field(default=None, description="Avatar image URL")
    email_verified: bool = Field(default=False, description="Email verification status")
    created_at: datetime = Field(description="Account creation timestamp")
    last_login_at: datetime | None = Field(
        default=None, description="Last login timestamp"
    )

    @field_validator("email_verified", mode="before")
    @classmethod
    def default_email_verified(cls, v: object) -> bool:
        """Coerce None to False for email verification status.

        Args:
            v: Input verification status value.

        Returns:
            Coerced boolean verification status.
        """
        if v is None:
            return False
        return bool(v)


class MessageResponse(BaseModel):
    """Generic status response payload."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(description="Status confirmation message")


class CreateTokenRequest(BaseModel):
    """Payload for issuing a personal access token."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        default="MCP Access Token",
        min_length=1,
        max_length=100,
        description="Human-readable token label",
    )


class ApiTokenResponse(BaseModel):
    """Personal access token metadata; never contains the plaintext token."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Token UUID")
    name: str = Field(description="Token label")
    token_prefix: str = Field(description="First eight characters for identification")
    created_at: datetime = Field(description="Creation timestamp")
    last_used_at: datetime | None = Field(
        default=None, description="Last authenticated use"
    )
    revoked_at: datetime | None = Field(
        default=None, description="Revocation timestamp"
    )


class CreateTokenResponse(ApiTokenResponse):
    """Newly issued token with its one-time plaintext value."""

    token: str = Field(description="One-time plaintext token; copy it now")
