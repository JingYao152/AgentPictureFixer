"""Tests for the stable API error contract."""

from __future__ import annotations

import pathlib
from typing import cast

from fastapi import status
import httpx
import pytest

from app.core.errors import AppError, ErrorCode
from app.main import app as main_app

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app"


def test_app_error_carries_code_and_params() -> None:
    """AppError exposes the status, code, detail, and params it was built with."""
    error = AppError(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        error_code=ErrorCode.OTP_RATE_LIMITED,
        detail="Please wait 30 seconds before requesting a new code.",
        params={"seconds": 30},
    )

    assert error.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert error.error_code is ErrorCode.OTP_RATE_LIMITED
    assert error.detail == "Please wait 30 seconds before requesting a new code."
    assert error.params == {"seconds": 30}


@pytest.mark.asyncio
async def test_application_error_returns_shared_envelope() -> None:
    """An unauthenticated request renders the shared error envelope."""
    transport = httpx.ASGITransport(app=main_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/auth/me")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {
        "detail": "Authentication required",
        "error_code": "auth.required",
        "params": {},
    }


@pytest.mark.asyncio
async def test_validation_failure_returns_stable_code() -> None:
    """A schema-violating body returns 422 with the validation error code."""
    transport = httpx.ASGITransport(app=main_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/auth/login", json={})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["error_code"] == ErrorCode.REQUEST_VALIDATION_FAILED
    assert body["params"] == {}
    assert isinstance(body["detail"], list)


def test_every_declared_code_is_emitted() -> None:
    """Every catalogue entry is raised somewhere outside the catalogue module.

    Codes cannot be emitted without a catalogue entry because AppError accepts
    only ErrorCode members, so this guards the other direction: dead entries.
    """
    sources = [
        path.read_text(encoding="utf-8")
        for path in APP_ROOT.rglob("*.py")
        if path.name != "errors.py"
    ]
    haystack = "\n".join(sources)

    unused = [
        member.name
        for member in ErrorCode
        if f"ErrorCode.{member.name}" not in haystack
    ]

    assert unused == []


def test_error_codes_are_unique() -> None:
    """Catalogue values are unique strings."""
    values = [member.value for member in ErrorCode]
    assert len(values) == len(set(values))


def test_error_code_is_a_string_on_the_wire() -> None:
    """ErrorCode serializes as its dotted string value."""
    assert str(ErrorCode.AUTH_INVALID_CREDENTIALS) == "auth.invalid_credentials"
    assert cast("str", ErrorCode.AUTH_INVALID_CREDENTIALS) == "auth.invalid_credentials"
