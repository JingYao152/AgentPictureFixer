"""Evaluation set loading rejects incomplete or malformed sets."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from pydantic import ValidationError
import pytest

from tests.eval.runner import load_eval_set

if TYPE_CHECKING:
    from pathlib import Path


def _case(case_id: str = "one", **overrides: object) -> dict[str, object]:
    """Build a minimal valid case payload.

    Args:
        case_id: Case identifier.
        **overrides: Fields to override.

    Returns:
        Case dictionary accepted by the model.
    """
    payload: dict[str, object] = {
        "case_id": case_id,
        "category": "single_action",
        "instruction": "水平翻转",
        "fixture": [{"tool": "flip_horizontal", "params": {}}],
        "expected": {
            "tools": ["flip_horizontal"],
            "require_confirmation": False,
            "terminal_status": "completed",
        },
    }
    payload.update(overrides)
    return payload


def _write(tmp_path: Path, payload: dict[str, object]) -> Path:
    """Write a case payload to a temporary evaluation set.

    Args:
        tmp_path: Temporary directory.
        payload: Evaluation set payload.

    Returns:
        Path to the written file.
    """
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_loader_rejects_missing_required_category(tmp_path: Path) -> None:
    """A set covering only one category is rejected at load time."""
    path = _write(tmp_path, {"version": "1", "cases": [_case()]})

    with pytest.raises(ValueError, match="required categories"):
        load_eval_set(path)


def test_loader_rejects_duplicate_case_id(tmp_path: Path) -> None:
    """Repeating a case identifier is rejected."""
    cases = [
        _case("dup", category=category)
        for category in (
            "single_action",
            "multi_step",
            "ambiguous_target",
            "unsupported",
            "needs_confirmation",
            "failure_retry",
        )
    ]
    cases.append(_case("dup", category="single_action"))

    with pytest.raises(ValueError, match="Duplicate"):
        load_eval_set(_write(tmp_path, {"version": "1", "cases": cases}))


def test_loader_rejects_unknown_param_operator(tmp_path: Path) -> None:
    """An unsupported constraint operator fails schema validation."""
    case = _case()
    case["expected"] = {
        "tools": ["flip_horizontal"],
        "param_constraints": [
            {"step": "step_1", "field": "layer_id", "op": "approximately", "value": 1}
        ],
    }
    cases = [
        case,
        *[
            _case(category, category=category)
            for category in (
                "multi_step",
                "ambiguous_target",
                "unsupported",
                "needs_confirmation",
                "failure_retry",
            )
        ],
    ]

    with pytest.raises(ValidationError):
        load_eval_set(_write(tmp_path, {"version": "1", "cases": cases}))


def test_loader_rejects_alternatives_for_non_plan_expectation(tmp_path: Path) -> None:
    """Alternative plan expectations are rejected outside plan mode."""
    case = _case(mode="auto", fixture=None, reply_fixture="ok")
    case["expected"] = {
        "mode": "reply",
        "tools": [],
        "alternatives": [{"tools": ["flip_horizontal"]}],
    }
    cases = [
        *[
            _case(category, category=category)
            for category in (
                "single_action",
                "multi_step",
                "ambiguous_target",
                "unsupported",
                "needs_confirmation",
                "failure_retry",
            )
        ],
        {**case, "case_id": "reply-with-alt", "category": "conversational_reply"},
    ]

    with pytest.raises(ValidationError):
        load_eval_set(_write(tmp_path, {"version": "1", "cases": cases}))
