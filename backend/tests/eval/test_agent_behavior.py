"""Runs the offline agent behavior evaluation and writes its report."""

from __future__ import annotations

from pathlib import Path

from tests.eval.report import build_report, render_markdown, write_reports
from tests.eval.runner import load_eval_sets, run_eval_set

CASES_PATH = Path(__file__).with_name("cases.json")
AGENT_MODES_CASES_PATH = Path(__file__).with_name("cases") / "agent-modes.json"
ARTIFACTS_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "eval"


def test_agent_behavior_evaluation() -> None:
    """Every recorded instruction keeps its expected plan and mode behavior."""
    eval_set = load_eval_sets([CASES_PATH, AGENT_MODES_CASES_PATH])

    results = run_eval_set(eval_set)
    report = build_report(eval_set.version, results)
    write_reports(report, ARTIFACTS_DIR)

    assert report.total >= 25
    assert report.failed == 0, render_markdown(report)
