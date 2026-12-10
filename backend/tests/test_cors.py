"""Unit tests for configurable CORS_ALLOW_ORIGINS and preflight handling."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.core.config import Settings


def test_cors_allow_origins_comma_separated_and_frontend_url() -> None:
    """Verify comma-separated origins parse and merge normalized FRONTEND_BASE_URL."""
    cfg = Settings(
        cors_allow_origins="https://a.example.com/, https://b.example.com",  # type: ignore[arg-type]
        frontend_base_url="https://staging.example.com/workspace?tab=1",
    )
    origins = cfg.resolved_cors_origins()
    assert origins == [
        "https://a.example.com",
        "https://b.example.com",
        "https://staging.example.com",
    ]


def test_cors_allow_origins_parses_json_array_and_deduplicates() -> None:
    """Verify JSON array origins parse and deduplicate against FRONTEND_BASE_URL."""
    cfg = Settings(
        cors_allow_origins='["https://staging.example.com/", "http://localhost:3000"]',  # type: ignore[arg-type]
        frontend_base_url="https://staging.example.com/",
    )
    assert cfg.resolved_cors_origins() == [
        "https://staging.example.com",
        "http://localhost:3000",
    ]


def test_cors_preflight_allows_configured_staging_origin() -> None:
    """Verify OPTIONS preflight echoes the configured Staging origin exactly."""
    cfg = Settings(frontend_base_url="https://staging.example.com")
    test_app = FastAPI()
    test_app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.resolved_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @test_app.get("/api/health")
    def _health() -> dict[str, str]:
        return {"message": "ok"}

    client = TestClient(test_app)
    resp = client.options(
        "/api/health",
        headers={
            "Origin": "https://staging.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.status_code == 200
    assert (
        resp.headers.get("access-control-allow-origin")
        == "https://staging.example.com"
    )
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_cors_allow_origins_env_comma_separated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real CORS_ALLOW_ORIGINS env var parses comma-separated values cleanly."""
    monkeypatch.setenv(
        "CORS_ALLOW_ORIGINS",
        "https://a.example.com,https://b.example.com/",
    )
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    assert cfg.cors_allow_origins == [
        "https://a.example.com",
        "https://b.example.com",
    ]
    assert cfg.resolved_cors_origins() == [
        "https://a.example.com",
        "https://b.example.com",
        "https://app.example.com",
    ]


@pytest.mark.parametrize(
    "bad_value",
    [
        "*",
        "https://a.example.com,*",
        "not-a-valid-origin",
        "ftp://files.example.com",
        "https://a.example.com/with-path",
    ],
)
def test_cors_allow_origins_rejects_wildcard_and_invalid_origins(
    monkeypatch: pytest.MonkeyPatch, bad_value: str
) -> None:
    """Verify wildcard '*' and malformed origins are rejected during validation."""
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", bad_value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "bad_url",
    [
        "*",
        "https://*.example.com",
        "ftp://app.example.com",
        "javascript:alert(1)",
        "not-a-url",
    ],
)
def test_frontend_base_url_rejects_wildcard_and_non_http_schemes(
    bad_url: str,
) -> None:
    """Verify FRONTEND_BASE_URL rejects wildcards and non-HTTP(S) schemes."""
    with pytest.raises(ValidationError):
        Settings(frontend_base_url=bad_url)
