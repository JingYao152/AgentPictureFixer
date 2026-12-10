"""API error envelope shared by every error response."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ApiError(BaseModel):
    """Machine-readable failure payload returned by every error response."""

    detail: str = Field(description="Human-readable English fallback message.")
    error_code: str = Field(description="Stable dotted error identifier.")
    params: dict[str, Any] = Field(
        default_factory=dict[str, Any],
        description="Named values the client interpolates into localized text.",
    )


# Documented error responses attached to every router. The runtime body is
# produced by the AppError handler in app.main; this only shapes OpenAPI.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiError},
    401: {"model": ApiError},
    404: {"model": ApiError},
    409: {"model": ApiError},
    429: {"model": ApiError},
    500: {"model": ApiError},
}

__all__ = ["ERROR_RESPONSES", "ApiError"]
