"""Stored pass-state baselines for live agent evaluation runs."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from pathlib import Path

    from tests.eval.runner import CaseResult


class Baseline:
    """Per-case pass states recorded for one model."""

    __slots__ = ("cases", "categories", "model", "recorded_at")

    def __init__(
        self,
        *,
        model: str,
        recorded_at: str,
        categories: list[str],
        cases: dict[str, str],
    ) -> None:
        """Initialize the baseline.

        Args:
            model: Planning model that produced the states.
            recorded_at: ISO timestamp of the recorded run.
            categories: Case categories present in the run; descriptive only.
                Regression gating uses the run's REQUIRED_CATEGORIES.
            cases: Per-case status keyed by case id.
        """
        self.model = model
        self.recorded_at = recorded_at
        self.categories = categories
        self.cases = cases

    def to_payload(self) -> dict[str, Any]:
        """Serialize the baseline.

        Returns:
            JSON-compatible payload.
        """
        return {
            "model": self.model,
            "recorded_at": self.recorded_at,
            "categories": self.categories,
            "cases": self.cases,
        }


def load_baseline(path: Path) -> Baseline | None:
    """Read a baseline file when it exists.

    Args:
        path: Baseline JSON path.

    Returns:
        Parsed baseline, or None when the file is absent.
    """
    if not path.exists():
        return None
    payload = cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))
    raw_cases = cast("dict[str, Any]", payload.get("cases", {}))
    return Baseline(
        model=str(payload.get("model", "")),
        recorded_at=str(payload.get("recorded_at", "")),
        categories=[
            str(item) for item in cast("list[object]", payload.get("categories", []))
        ],
        cases={str(key): str(value) for key, value in raw_cases.items()},
    )


def build_baseline(results: list[CaseResult], *, model: str) -> Baseline:
    """Build a baseline from one completed run.

    Args:
        results: Case results from the run.
        model: Planning model that produced them.

    Returns:
        Baseline capturing every executed case.
    """
    executed = [result for result in results if result.status != "skipped"]
    return Baseline(
        model=model,
        recorded_at=datetime.now(UTC).isoformat(),
        categories=sorted({result.category for result in executed}),
        cases={result.case_id: result.status for result in executed},
    )


def baseline_from_report(payload: dict[str, Any]) -> Baseline:
    """Build a baseline from a serialized live report.

    Args:
        payload: Parsed `live-latest.json` content.

    Returns:
        Baseline capturing every executed case in the report.

    Raises:
        ValueError: When the payload is not a live report.
    """
    if payload.get("mode") != "live":
        raise ValueError("baseline can only be built from a live report")
    raw_cases = cast("list[dict[str, Any]]", payload.get("cases", []))
    executed = [case for case in raw_cases if case.get("status") != "skipped"]
    return Baseline(
        model=str(payload.get("model", "")),
        recorded_at=datetime.now(UTC).isoformat(),
        categories=sorted({str(case.get("category", "")) for case in executed}),
        cases={
            str(case.get("case_id", "")): str(case.get("status", ""))
            for case in executed
        },
    )


def write_baseline(baseline: Baseline, path: Path) -> None:
    """Write a baseline file atomically.

    Args:
        baseline: Baseline to persist.
        path: Destination JSON path.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(
        json.dumps(baseline.to_payload(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def regressions(
    results: list[CaseResult],
    baseline: Baseline,
    *,
    required_categories: frozenset[str],
) -> list[CaseResult]:
    """Return cases that passed in the baseline and now fail.

    Args:
        results: Current run results.
        baseline: Stored pass states.
        required_categories: Categories that block on regression.

    Returns:
        Regressed results in run order, restricted to the required categories.
    """
    regressed: list[CaseResult] = []
    for result in results:
        if result.status != "failed":
            continue
        if result.category not in required_categories:
            continue
        if baseline.cases.get(result.case_id) == "passed":
            regressed.append(result)
    return regressed
