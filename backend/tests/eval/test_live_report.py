"""Live metrics, report separation, credential guards, and baseline rules."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from tests.eval.baseline import (
    Baseline,
    baseline_from_report,
    build_baseline,
    load_baseline,
    regressions,
    write_baseline,
)
from tests.eval.models import REQUIRED_CATEGORIES
from tests.eval.report import (
    CredentialLeakError,
    build_report,
    install_log_redaction,
    report_payload,
    write_reports,
)
from tests.eval.runner import CaseResult


def _result(
    case_id: str = "case",
    *,
    category: str = "single_action",
    status: str = "passed",
    tools_matched: bool | None = True,
    param_passed: int = 1,
    param_total: int = 2,
    latencies: list[float] | None = None,
    is_plan: bool = True,
) -> CaseResult:
    """Build a case result for report and baseline tests.

    Args:
        case_id: Case identifier.
        category: Behavior category.
        status: Case status.
        tools_matched: Whether the tool sequence matched.
        param_passed: Parameter constraints that held.
        param_total: Parameter constraints evaluated.
        latencies: Per-invocation latency samples.
        is_plan: Whether the case expected a plan.

    Returns:
        Case result.
    """
    return CaseResult(
        case_id=case_id,
        category=category,
        passed=status == "passed",
        status=status,
        failures=() if status == "passed" else ("tools expected a, got b",),
        expected_tools=("a",),
        actual_tools=("a",),
        invocations=len(latencies or []),
        latencies_ms=list(latencies or []),
        param_assertions_passed=param_passed,
        param_assertions_total=param_total,
        tools_matched=tools_matched,
        is_plan=is_plan,
    )


def test_report_excludes_skipped_cases_from_the_pass_rate() -> None:
    """Skipped cases are reported separately and never counted."""
    report = build_report(
        "1",
        [
            _result("ok"),
            _result("bad", status="failed"),
            CaseResult(
                case_id="scripted",
                category="guardrail",
                passed=False,
                status="skipped",
                skipped_reason="offline-guardrail",
                failures=(),
                expected_tools=(),
                actual_tools=(),
            ),
        ],
        mode="live",
        model="gpt-test",
    )

    assert report.total == 2
    assert report.passed == 1
    assert report.failed == 1
    assert [item.case_id for item in report.skipped] == ["scripted"]


def test_report_computes_accuracy_and_per_invocation_percentiles() -> None:
    """Accuracy counts plan cases; percentiles use every invocation sample."""
    report = build_report(
        "1",
        [
            _result("p1", latencies=[100.0, 300.0]),
            _result("p2", tools_matched=False, latencies=[200.0]),
            _result(
                "r1",
                category="conversational_reply",
                tools_matched=None,
                is_plan=False,
            ),
        ],
        mode="live",
        model="gpt-test",
    )
    payload = report.tool_accuracy

    assert payload == pytest.approx(0.5)
    samples = sorted(report.latencies_ms)
    assert samples == [100.0, 200.0, 300.0]
    assert report.invocations == 3
    assert report.param_assertions == (3, 6)


def test_live_and_offline_reports_use_separate_files(
    tmp_path: Path,
) -> None:
    """Writing a live report leaves the offline report untouched."""
    out_dir = tmp_path
    offline = build_report("1", [_result("a")])
    write_reports(offline, out_dir)
    offline_bytes = (out_dir / "latest.json").read_bytes()

    live = build_report("1", [_result("a")], mode="live", model="gpt-test")
    write_reports(live, out_dir, prefix="live-latest")

    assert (out_dir / "latest.json").read_bytes() == offline_bytes
    live_payload = json.loads((out_dir / "live-latest.json").read_text())
    assert live_payload["mode"] == "live"
    assert live_payload["model"] == "gpt-test"
    assert live_payload["tool_accuracy"] == pytest.approx(1.0)
    assert live_payload["latency_p50_ms"] is None


def test_write_reports_rejects_credential_content(tmp_path: Path) -> None:
    """A payload carrying a key never reaches disk."""
    leaky = _result("leaky", latencies=[1.0])
    report = build_report("1", [leaky], mode="live", model="sk-abcdef123456")

    with pytest.raises(CredentialLeakError):
        write_reports(report, tmp_path)
    assert not (tmp_path / "latest.json").exists()


def test_offline_report_has_no_live_metrics() -> None:
    """Offline runs keep the live metrics empty."""
    offline = build_report("1", [_result()])
    payload = report_payload(offline)

    assert payload["mode"] == "offline"
    assert payload["model"] == ""
    assert payload["baseline"] == "none"
    assert payload["tool_accuracy"] is None
    assert payload["invocations"] == 0
    assert payload["latency_p50_ms"] is None


def test_baseline_round_trips_and_detects_regressions(
    tmp_path: Path,
) -> None:
    """Only required-category cases moving passed to failed count as regressions."""
    baseline = build_baseline([_result("keep"), _result("drop")], model="m")
    path = tmp_path / "baseline.json"
    write_baseline(baseline, path)
    loaded = load_baseline(path)

    assert loaded is not None
    assert loaded.model == "m"
    assert loaded.cases == {"keep": "passed", "drop": "passed"}

    regressed = regressions(
        [
            _result("keep"),
            _result("drop", status="failed"),
            _result("new", category="guardrail", status="failed"),
        ],
        loaded,
        required_categories=REQUIRED_CATEGORIES,
    )

    assert [item.case_id for item in regressed] == ["drop"]


def test_missing_baseline_returns_none(tmp_path: Path) -> None:
    """An absent baseline file is not an error."""
    assert load_baseline(tmp_path / "missing.json") is None


def test_regression_ignores_non_required_categories() -> None:
    """A guardrail case cannot block the run."""
    baseline = Baseline(
        model="m",
        recorded_at="now",
        categories=["guardrail"],
        cases={"g": "passed"},
    )

    assert (
        regressions(
            [_result("g", category="guardrail", status="failed")],
            baseline,
            required_categories=REQUIRED_CATEGORIES,
        )
        == []
    )


def test_log_redaction_replaces_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A logged key is replaced before emission."""
    install_log_redaction()
    with caplog.at_level(logging.WARNING):
        logging.getLogger("tests.eval.probe").warning(
            "request failed for nvapi-SECRETVALUE123"
        )

    assert "nvapi-SECRETVALUE123" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_log_redaction_covers_lazy_args_and_exceptions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Lazy formatting arguments and tracebacks are redacted too."""
    install_log_redaction()
    logger = logging.getLogger("tests.eval.probe")

    def _raise() -> None:
        raise RuntimeError("bad key sk-liveABCDEFGH1234")

    with caplog.at_level(logging.WARNING):
        logger.warning("lazy %s", "nvapi-LAZYVALUE456")
        try:
            _raise()
        except RuntimeError:
            logger.warning("call failed", exc_info=True)

    assert "nvapi-LAZYVALUE456" not in caplog.text
    assert "sk-liveABCDEFGH1234" not in caplog.text
    assert caplog.text.count("[REDACTED]") >= 2


def test_log_redaction_covers_authorization_and_api_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Authorization headers and api_key assignments are redacted whole."""
    install_log_redaction()
    with caplog.at_level(logging.WARNING):
        logging.getLogger("tests.eval.probe").warning(
            "headers Authorization: Bearer opaque-token-abc123"
        )
        logging.getLogger("tests.eval.probe").warning(
            "headers Authorization: Basic dXNlcjpwYXNz"
        )
        logging.getLogger("tests.eval.probe").warning("config api_key=abc999")

    assert "opaque-token-abc123" not in caplog.text
    assert "dXNlcjpwYXNz" not in caplog.text
    assert "abc999" not in caplog.text


def test_timeout_env_falls_back_on_invalid_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-numeric timeout falls back to the default instead of raising."""
    from tests.eval import live as live_module

    monkeypatch.setenv("EVAL_TIMEOUT_SECONDS", "abc")

    assert live_module._model_config()["timeout"] == pytest.approx(60.0)


def test_baseline_rejects_an_offline_report() -> None:
    """A baseline cannot be built from an offline report."""
    offline = report_payload(build_report("1", [_result()]))

    with pytest.raises(ValueError, match="live report"):
        baseline_from_report(offline)
