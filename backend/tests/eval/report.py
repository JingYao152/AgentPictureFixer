"""JSON and Markdown reports for agent behavior evaluation."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import logging
import re
import traceback
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

    from tests.eval.runner import CaseResult

_CREDENTIAL_PATTERNS = re.compile(
    r"sk-[A-Za-z0-9._-]{4,}"
    r"|nvapi-[A-Za-z0-9._-]+"
    r"|Bearer\s+\S+"
    r"|Authorization\s*[:=][^\n,;]*"
    r"|api[_-]?key\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_SECRET_FIELD_NAMES = ("api_key", "authorization", "api-key")


class CredentialLeakError(RuntimeError):
    """Raised when report content about to be written contains a credential."""


class EvalReport:
    """Aggregated evaluation outcome."""

    __slots__ = ("baseline", "generated_at", "mode", "model", "results", "version")

    def __init__(
        self,
        *,
        version: str,
        generated_at: str,
        results: tuple[CaseResult, ...],
        mode: str = "offline",
        model: str = "",
        baseline: str = "none",
    ) -> None:
        """Initialize a report.

        Args:
            version: Evaluation set version.
            generated_at: ISO timestamp of the run.
            results: Per-case outcomes.
            mode: `offline` or `live`.
            model: Planning model used by a live run.
            baseline: `none`, `compared`, or `mismatch`.
        """
        self.version = version
        self.generated_at = generated_at
        self.results = results
        self.mode = mode
        self.model = model
        self.baseline = baseline

    @property
    def executed(self) -> tuple[CaseResult, ...]:
        """Cases that actually ran.

        Returns:
            Results whose status is not `skipped`.
        """
        return tuple(result for result in self.results if result.status != "skipped")

    @property
    def skipped(self) -> tuple[CaseResult, ...]:
        """Cases that were skipped.

        Returns:
            Results with a `skipped` status.
        """
        return tuple(result for result in self.results if result.status == "skipped")

    @property
    def total(self) -> int:
        """Number of executed cases.

        Returns:
            Executed case count, excluding skipped cases.
        """
        return len(self.executed)

    @property
    def passed(self) -> int:
        """Passing case count.

        Returns:
            Number of executed cases without failures.
        """
        return sum(1 for result in self.executed if result.passed)

    @property
    def failed(self) -> int:
        """Failing case count.

        Returns:
            Number of executed cases with at least one failure.
        """
        return self.total - self.passed

    @property
    def ok(self) -> bool:
        """Whether every executed case passed.

        Returns:
            True when no executed case failed.
        """
        return self.failed == 0

    @property
    def invocations(self) -> int:
        """Model invocations consumed by the run.

        Returns:
            Sum of per-case invocation counts.
        """
        return sum(result.invocations for result in self.results)

    @property
    def latencies_ms(self) -> list[float]:
        """Every per-invocation latency sample.

        Returns:
            Flat list of latency samples in milliseconds.
        """
        return [sample for result in self.results for sample in result.latencies_ms]

    @property
    def tool_accuracy(self) -> float | None:
        """Fraction of executed plan cases whose tool sequence matched.

        Returns:
            Accuracy in [0, 1], or None when no plan case ran.
        """
        matched = [
            result
            for result in self.executed
            if result.is_plan and result.tools_matched is not None
        ]
        if not matched:
            return None
        return sum(1 for result in matched if result.tools_matched) / len(matched)

    @property
    def param_assertions(self) -> tuple[int, int]:
        """Parameter constraint totals.

        Returns:
            Tuple of passed and evaluated constraint counts.
        """
        passed = sum(result.param_assertions_passed for result in self.executed)
        total = sum(result.param_assertions_total for result in self.executed)
        return passed, total


def _percentile(samples: list[float], fraction: float) -> float | None:
    """Return a nearest-rank percentile of the samples.

    Args:
        samples: Numeric samples.
        fraction: Fraction in [0, 1].

    Returns:
        The percentile value, or None for an empty sample.
    """
    if not samples:
        return None
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def build_report(
    version: str,
    results: list[CaseResult],
    *,
    mode: str = "offline",
    model: str = "",
    baseline: str = "none",
) -> EvalReport:
    """Build a timestamped report from case results.

    Args:
        version: Evaluation set version.
        results: Per-case outcomes.
        mode: `offline` or `live`.
        model: Planning model used by a live run.
        baseline: `none`, `compared`, or `mismatch`.

    Returns:
        Report ready for serialization.
    """
    return EvalReport(
        version=version,
        generated_at=datetime.now(UTC).isoformat(),
        results=tuple(results),
        mode=mode,
        model=model,
        baseline=baseline,
    )


def report_payload(report: EvalReport) -> dict[str, Any]:
    """Serialize a report into a JSON-ready dictionary.

    Args:
        report: Report to serialize.

    Returns:
        JSON-compatible payload.
    """
    latencies = report.latencies_ms
    param_passed, param_total = report.param_assertions
    return {
        "version": report.version,
        "generated_at": report.generated_at,
        "mode": report.mode,
        "model": report.model,
        "baseline": report.baseline,
        "total": report.total,
        "passed": report.passed,
        "failed": report.failed,
        "tool_accuracy": report.tool_accuracy if report.mode == "live" else None,
        "param_assertions_passed": param_passed,
        "param_assertions_total": param_total,
        "invocations": report.invocations,
        "latency_p50_ms": _percentile(latencies, 0.5),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "skipped": [
            {
                "case_id": result.case_id,
                "category": result.category,
                "reason": result.skipped_reason,
            }
            for result in report.skipped
        ],
        "cases": [
            {
                "case_id": result.case_id,
                "category": result.category,
                "status": result.status,
                "passed": result.passed,
                "failures": list(result.failures),
                "expected_tools": list(result.expected_tools),
                "actual_tools": list(result.actual_tools),
                "invocations": result.invocations,
                "latency_ms": sum(result.latencies_ms),
            }
            for result in report.results
        ],
    }


def render_markdown(report: EvalReport) -> str:
    """Render a human-readable Markdown report.

    Args:
        report: Report to render.

    Returns:
        Markdown document.
    """
    latencies = report.latencies_ms
    param_passed, param_total = report.param_assertions
    accuracy = report.tool_accuracy
    lines = [
        f"# Agent Behavior Evaluation ({report.mode})",
        "",
        f"- Version: `{report.version}`",
        f"- Generated: `{report.generated_at}`",
        f"- Result: **{report.passed}/{report.total} passed**",
    ]
    if report.model:
        lines.append(f"- Model: `{report.model}`")
    if report.mode == "live":
        lines.append(f"- Baseline: `{report.baseline}`")
    if report.mode == "live":
        p50 = _percentile(latencies, 0.5)
        p95 = _percentile(latencies, 0.95)
        accuracy_text = (
            f"- Tool accuracy: **{accuracy:.0%}**"
            if accuracy is not None
            else "- Tool accuracy: n/a"
        )
        latency_text = (
            f"- Latency p50/p95: {p50:.0f}ms / {p95:.0f}ms"
            if p50 is not None and p95 is not None
            else "- Latency p50/p95: n/a"
        )
        lines.extend(
            [
                accuracy_text,
                f"- Parameter assertions: {param_passed}/{param_total}",
                f"- Model invocations: {report.invocations}",
                latency_text,
            ]
        )
    lines.extend(
        [
            "",
            "| Case | Category | Result | Expected tools | Actual tools |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for result in report.results:
        expected = ", ".join(result.expected_tools) or "—"
        actual = ", ".join(result.actual_tools) or "—"
        status = result.status.upper()
        lines.append(
            f"| `{result.case_id}` | {result.category} | {status} "
            f"| {expected} | {actual} |"
        )

    if report.skipped:
        lines.extend(["", "## Skipped", ""])
        for result in report.skipped:
            lines.append(f"- `{result.case_id}`: {result.skipped_reason}")

    failures = [result for result in report.results if result.status == "failed"]
    if failures:
        lines.extend(["", "## Failures", ""])
        for result in failures:
            lines.append(f"### `{result.case_id}`")
            lines.extend(f"- {reason}" for reason in result.failures)
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def check_credentials(content: str, *, field: str = "report") -> None:
    """Reject content that looks like it carries a provider credential.

    Args:
        content: Serialized payload about to be written.
        field: Human-readable field name for the error message.

    Raises:
        CredentialLeakError: When a credential pattern is present.
    """
    match = _CREDENTIAL_PATTERNS.search(content)
    if match is None:
        return
    lowered = content[: max(0, match.start())].lower()
    offending = next(
        (name for name in _SECRET_FIELD_NAMES if name in lowered), "credential pattern"
    )
    raise CredentialLeakError(f"Refusing to write {field}: content matches {offending}")


def write_reports(
    report: EvalReport, out_dir: Path, *, prefix: str = "latest"
) -> tuple[Path, Path]:
    """Write JSON and Markdown reports to disk.

    Args:
        report: Report to persist.
        out_dir: Directory receiving the report files.
        prefix: File stem, such as `latest` or `live-latest`.

    Returns:
        Paths of the JSON and Markdown files. Raises `CredentialLeakError`
        when the payload contains a credential pattern.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{prefix}.json"
    markdown_path = out_dir / f"{prefix}.md"
    payload_text = (
        json.dumps(report_payload(report), ensure_ascii=False, indent=2) + "\n"
    )
    markdown_text = render_markdown(report)
    check_credentials(payload_text, field=str(json_path))
    check_credentials(markdown_text, field=str(markdown_path))
    json_path.write_text(payload_text, encoding="utf-8")
    markdown_path.write_text(markdown_text, encoding="utf-8")
    return json_path, markdown_path


class CredentialRedactingFilter:
    """Log filter that replaces credential patterns with a placeholder."""

    def __init__(self) -> None:
        """Initialize the filter."""
        self._active = True

    def filter(self, record: object) -> bool:
        """Redact the record message in place.

        Args:
            record: Log record produced by the logging module.

        Returns:
            True so the record is always emitted.
        """
        if not self._active:
            return True
        try:
            message = record.getMessage()  # type: ignore[attr-defined]
        except Exception:
            message = str(getattr(record, "msg", ""))
        if _CREDENTIAL_PATTERNS.search(message):
            record.msg = _CREDENTIAL_PATTERNS.sub("[REDACTED]", message)  # type: ignore[attr-defined]
            record.args = ()  # type: ignore[attr-defined]
        exc_info = getattr(record, "exc_info", None)
        if exc_info:
            formatted = "".join(traceback.format_exception(*exc_info))
            if _CREDENTIAL_PATTERNS.search(formatted):
                record.exc_text = _CREDENTIAL_PATTERNS.sub(  # type: ignore[attr-defined]
                    "[REDACTED]", formatted
                )
        return True


def install_log_redaction() -> CredentialRedactingFilter:
    """Attach the redacting filter to the root logger for a live run.

    Returns:
        The installed filter, so callers can remove it afterwards.
    """
    logger = logging.getLogger()
    if not logger.handlers:
        logging.basicConfig(level=logging.WARNING)
    log_filter = CredentialRedactingFilter()
    for existing in logger.handlers:
        existing.addFilter(log_filter)
    logger.addFilter(log_filter)
    return log_filter
