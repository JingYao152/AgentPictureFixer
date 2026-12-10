"""Fixtures for live end-to-end tests."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from tests.e2e.helpers import (
    LiveBudget,
    preflight_problems,
    purge_live_user,
    register_live_user,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.e2e.helpers import LiveUser


@pytest.fixture(scope="session")
def e2e_services() -> None:
    """Skip E2E tests unless the full local stack is running."""
    if os.getenv("E2E") != "1":
        pytest.skip("Set E2E=1 to run live end-to-end tests")
    problems = preflight_problems()
    if problems:
        pytest.skip("\n".join(problems))


@pytest.fixture(scope="module")
def live_budget() -> Iterator[LiveBudget]:
    """Provide a per-module real generation budget.

    Yields:
        Budget tracker for the module.
    """
    budget = LiveBudget()
    yield budget
    assert budget.used <= budget.cap


@pytest.fixture
def live_user(e2e_services: None) -> Iterator[LiveUser]:
    """Provide a disposable authenticated user.

    Yields:
        Registered live user.
    """
    del e2e_services
    user = register_live_user()
    yield user
    purge_live_user(user)


@pytest.fixture(scope="module")
def live_module_user(e2e_services: None) -> Iterator[LiveUser]:
    """Provide one disposable authenticated user for a module.

    Yields:
        Registered live user.
    """
    del e2e_services
    user = register_live_user()
    yield user
    purge_live_user(user)
