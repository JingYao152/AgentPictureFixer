"""Shared pytest fixtures for deterministic unit tests."""

from __future__ import annotations

import os

import pytest

from app.core.config import settings


def _live_mode() -> bool:
    """Return whether live providers or the live stack are under test.

    Returns:
        True when live or E2E environment flags are enabled.
    """
    return os.getenv("REAL_PROVIDER_SMOKE") == "1" or os.getenv("E2E") == "1"


@pytest.fixture(autouse=True)
def _isolate_provider_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep offline tests independent of local .env provider entries.

    Args:
        monkeypatch: Pytest patching helper.
    """
    if _live_mode():
        return
    monkeypatch.setattr(settings, "cloud_providers", [])
    monkeypatch.setattr(settings, "sam_remote_url", None)
    monkeypatch.setattr(settings, "sam_remote_api_key", None)
    monkeypatch.delenv("SAM_REMOTE_URL", raising=False)
    monkeypatch.delenv("SAM_REMOTE_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def _disable_llm_planner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep offline tests offline: planning falls back unless a test opts in.

    Args:
        monkeypatch: Pytest patching helper.
    """
    if _live_mode():
        return
    from app.agent.planner import get_planner

    monkeypatch.setattr(settings, "planner_enabled", False)
    get_planner.cache_clear()


class _NullCacheRedis:
    """Per-test isolated cache double preventing cross-test Redis state leakage."""

    async def get(self, _key: str) -> None:
        return None

    async def set(
        self,
        _key: str,
        _value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool:
        _ = nx, ex
        return True

    async def delete(self, _key: str) -> int:
        return 0

    async def eval(
        self,
        _script: str,
        _numkeys: int,
        *args: str,
    ) -> list[int]:
        limit = int(args[3]) if len(args) > 3 else 240
        return [1, max(0, limit - 1), 0]


@pytest.fixture(autouse=True)
def _isolate_rate_limit_and_auth_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep offline tests isolated from shared local Redis rate-limit/auth state.

    Individual tests that verify rate limiting or auth caching override
    ``get_cache_redis_client`` with their own fake Redis double.

    Args:
        monkeypatch: Pytest patching helper.
    """
    if _live_mode():
        return
    from app.agent import planner
    from app.core import rate_limit
    from app.services import token_svc, vision_observe_svc

    null_redis = _NullCacheRedis()
    monkeypatch.setattr(rate_limit, "_get_rate_limit_redis_client", lambda: null_redis)
    monkeypatch.setattr(token_svc, "get_cache_redis_client", lambda: null_redis)
    monkeypatch.setattr(planner, "_get_cache_redis_client", lambda: null_redis)
    monkeypatch.setattr(
        vision_observe_svc, "_get_cache_redis_client", lambda: null_redis
    )
