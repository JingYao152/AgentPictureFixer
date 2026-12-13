#!/usr/bin/env python3
"""Unified CLI runner for AgentPictureFixer 100x loadtest & chaos suite."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import IO, TYPE_CHECKING, Any
import urllib.error
import urllib.parse
import urllib.request

if TYPE_CHECKING:
    from http.client import HTTPMessage

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib.prom_client import (  # ruff: ignore[module-import-not-at-top-of-file]
    MetricsSnapshot,
    diff_snapshots,
    parse_prometheus_text,
    validate_http_url,
)
from slo_gate import (  # ruff: ignore[module-import-not-at-top-of-file]
    evaluate_artifact,
    format_markdown_report,
    load_tier_slo,
    run_self_test,
)

VALID_SCENARIOS: tuple[str, ...] = ("a", "b", "c", "d")
_SAFE_DOCKER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
_SAFE_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
_DEFAULT_SESSION_ID = "00000000-0000-4000-8000-000000000001"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTP redirect handler that refuses redirects to prevent token forwarding."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Reject HTTP redirects when scraping internal /metrics endpoints.

        Args:
            req: Original HTTP request.
            fp: Response file-like object.
            code: HTTP redirect status code.
            msg: HTTP status message.
            headers: Response headers.
            newurl: Target redirect URL.

        Raises:
            urllib.error.HTTPError: Always raised to block redirects.
        """
        _ = (fp, newurl)
        raise urllib.error.HTTPError(
            req.full_url, code, f"Redirects are disallowed ({msg})", headers, None
        )


class PreflightError(ValueError):
    """Raised when live-mode preflight or chaos safety validation fails."""


@dataclass(frozen=True)
class LiveRunConfig:
    """Validated configuration for live loadtest suite orchestration."""

    tier: str
    base_url: str
    metrics_url: str
    jwt_token: str
    metrics_token: str | None
    hot_pat_pool: str | None
    scenarios: tuple[str, ...]
    output_dir: Path
    session_id: str
    fault_inject_url: str | None
    allow_chaos: bool
    skip_chaos: bool
    chaos_docker_service: str | None
    chaos_target_pid: int | None
    tool_run_status_url: str | None
    batch_status_url: str | None
    quota_status_url: str | None
    metrics_timeout_seconds: float


def _validate_tiers_config() -> dict[str, Any]:
    """Validate config/tiers.json contains all required tier profiles and SLO keys.

    Returns:
        Parsed tiers configuration dictionary.

    Raises:
        ValueError: If any required tier profile is missing.
    """
    config_path = SCRIPT_DIR / "config" / "tiers.json"
    data = json.loads(config_path.read_text(encoding="utf-8"))
    tiers = data.get("tiers", {})
    required_tiers = {"smoke", "10x", "50x", "100x"}
    missing = required_tiers - set(tiers)
    if missing:
        raise ValueError(f"tiers.json missing required tiers: {sorted(missing)}")
    return dict(data)


def _validate_k6_esm_script(script_path: Path) -> str:
    """Validate a k6 ES module script via k6 inspect or node syntax check.

    Args:
        script_path: Path to the k6 JavaScript ES module file.

    Returns:
        Name of the validator command used.

    Raises:
        RuntimeError: If neither k6 nor node is available in PATH.
    """
    if shutil.which("k6"):
        subprocess.run(
            ["k6", "inspect", str(script_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        return "k6 inspect"
    if shutil.which("node"):
        source = script_path.read_text(encoding="utf-8")
        subprocess.run(
            ["node", "--input-type=module", "--check"],
            input=source,
            check=True,
            capture_output=True,
            text=True,
        )
        return "node --input-type=module --check"
    raise RuntimeError("Neither k6 nor node is available to validate k6 ESM scripts")


def _run_python_json(cmd: list[str]) -> dict[str, Any]:
    """Run a child Python loadtest script and parse its JSON stdout.

    Args:
        cmd: Subprocess command argument list.

    Returns:
        Parsed JSON object emitted by the child script.
    """
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return dict(json.loads(proc.stdout))


def _collect_secrets(
    jwt_token: str,
    metrics_token: str | None,
    hot_pat_pool: str | None,
) -> list[str]:
    """Collect all non-empty secret strings for redaction, longest first.

    Args:
        jwt_token: Bearer JWT token if configured.
        metrics_token: Metrics endpoint bearer token if configured.
        hot_pat_pool: Comma-separated hot PAT token pool if configured.

    Returns:
        Deduplicated list of secret strings ordered from longest to shortest.
    """
    candidates: set[str] = set()
    if jwt_token:
        candidates.add(jwt_token)
    if metrics_token:
        candidates.add(metrics_token)
    if hot_pat_pool:
        candidates.add(hot_pat_pool)
        for token in hot_pat_pool.split(","):
            cleaned = token.strip()
            if cleaned:
                candidates.add(cleaned)
    return sorted(candidates, key=len, reverse=True)


def _redact_secrets(text: str, secrets: Sequence[str]) -> str:
    """Replace any occurrence of secret values in ``text`` with ``[REDACTED]``.

    Args:
        text: Input text to sanitize.
        secrets: Secret values to strip.

    Returns:
        Sanitized text with all secret occurrences replaced.
    """
    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def _sanitize_for_json(value: object, secrets: Sequence[str]) -> object:
    """Recursively redact secret strings from JSON-serializable structures.

    Args:
        value: Arbitrary JSON-serializable object.
        secrets: Secret values to strip.

    Returns:
        Sanitized copy safe for persistence and console output.
    """
    if isinstance(value, str):
        return _redact_secrets(value, secrets)
    if isinstance(value, Mapping):
        sanitized_dict: dict[str, object] = {}
        for key, item in value.items():
            clean_key = _redact_secrets(str(key), secrets)
            sanitized_dict[clean_key] = _sanitize_for_json(item, secrets)
        return sanitized_dict
    if isinstance(value, list):
        return [_sanitize_for_json(item, secrets) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_for_json(item, secrets) for item in value]
    return value


def _sanitize_dict(
    mapping: Mapping[str, Any], secrets: Sequence[str]
) -> dict[str, Any]:
    """Return a secret-redacted dictionary copy.

    Args:
        mapping: Input dictionary to sanitize.
        secrets: Secret values to strip.

    Returns:
        Sanitized dictionary copy.
    """
    result = _sanitize_for_json(dict(mapping), secrets)
    assert isinstance(result, dict)
    return result


def _validate_live_url(raw_url: str, label: str) -> str:
    """Validate that a live URL uses http/https without embedded credentials.

    Args:
        raw_url: Candidate URL string.
        label: CLI option name for diagnostic error messages.

    Returns:
        Validated URL string stripped of surrounding whitespace.

    Raises:
        PreflightError: If the URL is empty, malformed, uses a disallowed scheme,
            or embeds credentials.
    """
    url = raw_url.strip()
    if not url or any(ch.isspace() for ch in url):
        raise PreflightError(
            f"Invalid {label}: URL must not be empty or contain spaces"
        )
    parsed = urllib.parse.urlparse(url)
    if parsed.username is not None or parsed.password is not None:
        raise PreflightError(
            f"Invalid {label}: URL must not contain embedded credentials"
        )
    try:
        validate_http_url(url)
    except ValueError as exc:
        raise PreflightError(f"Invalid {label}: {exc}") from exc
    return url


def _parse_scenarios(raw_scenarios: str) -> tuple[str, ...]:
    """Parse and validate comma-separated scenario identifiers (subset of a,b,c,d).

    Args:
        raw_scenarios: Comma-separated scenario selector string.

    Returns:
        Deduplicated tuple of validated scenario keys.

    Raises:
        PreflightError: If no scenarios are specified or any key is unknown.
    """
    parsed: list[str] = []
    seen: set[str] = set()
    for token in raw_scenarios.split(","):
        cleaned = token.strip().lower()
        if not cleaned:
            continue
        if cleaned not in VALID_SCENARIOS:
            raise PreflightError(
                f"Unknown scenario '{cleaned}'; expected subset of "
                f"{','.join(VALID_SCENARIOS)}"
            )
        if cleaned not in seen:
            seen.add(cleaned)
            parsed.append(cleaned)
    if not parsed:
        raise PreflightError("At least one scenario must be selected via --scenarios")
    return tuple(parsed)


def _validate_live_config(args: argparse.Namespace) -> LiveRunConfig:
    """Validate all live-mode prerequisites, URLs, binaries, and chaos guards.

    Args:
        args: Parsed CLI namespace.

    Returns:
        Validated ``LiveRunConfig`` ready for execution.

    Raises:
        PreflightError: If any fail-closed preflight or safety check fails.
    """
    try:
        _validate_tiers_config()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise PreflightError(f"Invalid tiers configuration: {exc}") from exc

    scenarios = _parse_scenarios(str(args.scenarios))

    raw_base_url = args.base_url or os.getenv("BASE_URL") or ""
    raw_metrics_url = args.metrics_url or os.getenv("METRICS_URL") or ""
    if not raw_base_url or not raw_metrics_url:
        raise PreflightError(
            "Live suite execution requires explicit --base-url (or BASE_URL) and "
            "--metrics-url (or METRICS_URL). Pass --dry-run for local/CI validation."
        )

    base_url = _validate_live_url(str(raw_base_url), "--base-url").rstrip("/")
    metrics_url = _validate_live_url(str(raw_metrics_url), "--metrics-url")

    fault_inject_url = (
        _validate_live_url(str(args.fault_inject_url), "--fault-inject-url")
        if args.fault_inject_url
        else None
    )
    tool_run_status_url = (
        _validate_live_url(str(args.tool_run_status_url), "--tool-run-status-url")
        if args.tool_run_status_url
        else None
    )
    batch_status_url = (
        _validate_live_url(str(args.batch_status_url), "--batch-status-url")
        if args.batch_status_url
        else None
    )
    quota_status_url = (
        _validate_live_url(str(args.quota_status_url), "--quota-status-url")
        if args.quota_status_url
        else None
    )

    if ("a" in scenarios or "b" in scenarios) and not shutil.which("k6"):
        raise PreflightError(
            "k6 binary not found in PATH; install k6 or exclude scenarios a,b"
        )

    allow_chaos = bool(args.allow_chaos)
    skip_chaos = bool(args.skip_chaos)
    if allow_chaos and skip_chaos:
        raise PreflightError("Cannot combine --allow-chaos with --skip-chaos")

    chaos_docker_service: str | None = (
        str(args.chaos_docker_service).strip() if args.chaos_docker_service else None
    )
    chaos_target_pid: int | None = args.chaos_target_pid

    if "d" in scenarios and not skip_chaos:
        if not allow_chaos:
            raise PreflightError(
                "Scenario D chaos execution is blocked by default: pass "
                "--allow-chaos with a validated worker target and recovery status URL, "
                "pass --skip-chaos to skip Scenario D explicitly, or omit 'd' from "
                "--scenarios."
            )
        if bool(chaos_docker_service) == (chaos_target_pid is not None):
            raise PreflightError(
                "Scenario D with --allow-chaos requires exactly one target: "
                "--chaos-docker-service <worker-name> or --chaos-target-pid <pid>"
            )
        if chaos_docker_service is not None and (
            not _SAFE_DOCKER_NAME_RE.match(chaos_docker_service)
            or "worker" not in chaos_docker_service.lower()
        ):
            raise PreflightError(
                "Refusing unsafe or non-worker --chaos-docker-service target: "
                f"{chaos_docker_service!r}"
            )
        if chaos_target_pid is not None and (
            chaos_target_pid <= 1 or chaos_target_pid in {os.getpid(), os.getppid()}
        ):
            raise PreflightError(
                f"Refusing unsafe --chaos-target-pid value: {chaos_target_pid}"
            )
        if not tool_run_status_url and not batch_status_url:
            raise PreflightError(
                "Scenario D with --allow-chaos requires --tool-run-status-url "
                "and/or --batch-status-url to verify recovery"
            )

    # Prefer environment variables over CLI flags to reduce process-list exposure.
    jwt_token = str(os.getenv("LOADTEST_JWT") or args.jwt_token or "")
    metrics_token_raw = os.getenv("METRICS_BEARER_TOKEN") or args.metrics_token
    metrics_token = str(metrics_token_raw) if metrics_token_raw else None
    hot_pat_pool_raw = os.getenv("HOT_PAT_POOL") or args.hot_pat_pool
    hot_pat_pool = str(hot_pat_pool_raw) if hot_pat_pool_raw else None

    if args.output_dir:
        output_dir = Path(str(args.output_dir))
    else:
        output_dir = Path(tempfile.mkdtemp(prefix=f"apf-loadtest-{args.tier}-"))

    session_id = str(args.session_id).strip()
    if not _SAFE_SESSION_ID_RE.match(session_id) or ".." in session_id:
        raise PreflightError(f"Invalid --session-id: {session_id!r}")

    metrics_timeout = float(args.metrics_timeout)
    if not math.isfinite(metrics_timeout) or metrics_timeout <= 0:
        raise PreflightError(
            "Invalid --metrics-timeout: must be a positive finite number, "
            f"got {metrics_timeout}"
        )

    return LiveRunConfig(
        tier=str(args.tier),
        base_url=base_url,
        metrics_url=metrics_url,
        jwt_token=jwt_token,
        metrics_token=metrics_token,
        hot_pat_pool=hot_pat_pool,
        scenarios=scenarios,
        output_dir=output_dir,
        session_id=session_id,
        fault_inject_url=fault_inject_url,
        allow_chaos=allow_chaos,
        skip_chaos=skip_chaos,
        chaos_docker_service=chaos_docker_service,
        chaos_target_pid=chaos_target_pid,
        tool_run_status_url=tool_run_status_url,
        batch_status_url=batch_status_url,
        quota_status_url=quota_status_url,
        metrics_timeout_seconds=metrics_timeout,
    )


def _scrape_metrics_text(
    metrics_url: str,
    *,
    bearer_token: str | None = None,
    timeout_seconds: float = 5.0,
) -> str:
    """Fetch raw Prometheus exposition text from an internal /metrics endpoint.

    Args:
        metrics_url: Validated http/https metrics endpoint URL.
        bearer_token: Optional Bearer token for Authorization header.
        timeout_seconds: HTTP request timeout in seconds.

    Returns:
        Raw UTF-8 Prometheus exposition text.
    """
    validate_http_url(metrics_url)
    headers = {"Accept": "text/plain"}
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    req = urllib.request.Request(metrics_url, headers=headers, method="GET")
    opener = urllib.request.build_opener(_NoRedirectHandler)
    with opener.open(req, timeout=timeout_seconds) as resp:
        return str(resp.read().decode("utf-8", errors="replace"))


def _build_child_env(
    config: LiveRunConfig,
    extra_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct child subprocess environment with env-only secret injection.

    Args:
        config: Validated live run configuration.
        extra_env: Additional scenario-specific environment variables.

    Returns:
        Environment dictionary safe to pass to ``subprocess.run``.
    """
    env = dict(os.environ)
    env["TIER"] = config.tier
    env["BASE_URL"] = config.base_url
    env["METRICS_URL"] = config.metrics_url
    env["SESSION_ID"] = config.session_id
    if config.jwt_token:
        env["JWT_TOKEN"] = config.jwt_token
    else:
        env.pop("JWT_TOKEN", None)
    if config.metrics_token:
        env["METRICS_BEARER_TOKEN"] = config.metrics_token
    else:
        env.pop("METRICS_BEARER_TOKEN", None)
    if config.hot_pat_pool:
        env["HOT_PAT_POOL"] = config.hot_pat_pool
    else:
        env.pop("HOT_PAT_POOL", None)
    if extra_env:
        env.update(extra_env)
    return env


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    """Parse a JSON object from text, returning None if invalid or non-dict.

    Args:
        raw_text: Raw JSON string candidate.

    Returns:
        Parsed dictionary or None if parsing fails.
    """
    stripped = raw_text.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return dict(parsed) if isinstance(parsed, dict) else None


def _run_scenario_process(
    *,
    scenario_key: str,
    cmd: list[str],
    env: dict[str, str],
    artifact_path: Path,
    secrets: Sequence[str],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Run a child scenario command and load its JSON summary artifact safely.

    Args:
        scenario_key: Scenario identifier (``a``, ``b``, ``c``, or ``d``).
        cmd: Subprocess argument list (never includes secrets).
        env: Subprocess environment mapping.
        artifact_path: Expected output JSON path for the scenario.
        secrets: Secret values to redact from diagnostics and artifacts.

    Returns:
        Tuple of ``(parsed_summary_or_none, status_record)``.
    """
    proc = subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    summary: dict[str, Any] | None = None
    if artifact_path.is_file():
        raw_artifact = artifact_path.read_text(encoding="utf-8")
        summary = _parse_json_object(raw_artifact)
        if summary is None:
            artifact_path.write_text(
                _redact_secrets(raw_artifact, secrets),
                encoding="utf-8",
            )
    if summary is None and proc.stdout:
        summary = _parse_json_object(proc.stdout)
        if summary is not None:
            sanitized_summary = _sanitize_dict(summary, secrets)
            artifact_path.write_text(
                json.dumps(sanitized_summary, indent=2) + "\n",
                encoding="utf-8",
            )
            summary = sanitized_summary
    elif summary is not None:
        sanitized_summary = _sanitize_dict(summary, secrets)
        artifact_path.write_text(
            json.dumps(sanitized_summary, indent=2) + "\n",
            encoding="utf-8",
        )
        summary = sanitized_summary

    scenario_passed = (
        None if summary is None or "passed" not in summary else bool(summary["passed"])
    )
    status_record: dict[str, Any] = {
        "scenario": scenario_key,
        "exit_code": int(proc.returncode),
        "artifact_loaded": summary is not None,
    }
    if scenario_passed is not None:
        status_record["scenario_passed"] = scenario_passed
    if proc.returncode != 0 and proc.stderr:
        status_record["stderr_excerpt"] = _redact_secrets(proc.stderr.strip(), secrets)[
            :500
        ]
    return summary, status_record


def _histogram_quantile_if_observed(
    delta: MetricsSnapshot,
    metric_base_name: str,
    quantile: float,
    labels: Mapping[str, str] | None = None,
) -> float | None:
    """Estimate histogram quantile only when at least one new observation exists.

    Args:
        delta: Diffed Prometheus snapshot.
        metric_base_name: Base histogram metric name without ``_bucket``.
        quantile: Target quantile in ``[0.0, 1.0]``.
        labels: Optional label filter subset.

    Returns:
        Estimated quantile value, or None if no new observations were recorded.
    """
    inf_labels = dict(labels or {})
    inf_labels["le"] = "+Inf"
    inf_samples = delta.filter(f"{metric_base_name}_bucket", inf_labels)
    if not inf_samples or sum(sample.value for sample in inf_samples) <= 0.0:
        return None
    return delta.histogram_quantile(metric_base_name, quantile, labels)


def _derive_prometheus_metrics(
    before_snap: MetricsSnapshot,
    after_snap: MetricsSnapshot,
    elapsed_seconds: float,
    tier_slo: Mapping[str, float],
) -> dict[str, Any]:
    """Derive live SLO metrics from before/after Prometheus snapshots.

    Args:
        before_snap: Parsed Prometheus snapshot captured before workloads.
        after_snap: Parsed Prometheus snapshot captured after workloads.
        elapsed_seconds: Wall-clock duration between before and after scrapes.
        tier_slo: Tier SLO thresholds from ``config/tiers.json``.

    Returns:
        Dictionary of measured Prometheus-derived SLO metrics (missing series omitted).
    """
    delta = diff_snapshots(before_snap, after_snap)
    derived: dict[str, Any] = {}

    if after_snap.filter("apf_db_pool_timeout_total") or before_snap.filter(
        "apf_db_pool_timeout_total"
    ):
        derived["db_pool_timeouts"] = int(delta.sum_value("apf_db_pool_timeout_total"))

    pubsub_max = after_snap.max_value("apf_redis_pubsub_connections")
    if pubsub_max is not None:
        derived["redis_pubsub_connections"] = int(pubsub_max)

    lag_p99 = _histogram_quantile_if_observed(delta, "apf_eventloop_lag_ms", 0.99)
    if lag_p99 is not None:
        derived["eventloop_lag_p99_ms"] = round(lag_p99, 2)

    wait_p95 = _histogram_quantile_if_observed(
        delta, "apf_arq_queue_wait_seconds", 0.95, {"queue": "q:io_cloud"}
    )
    if wait_p95 is not None:
        derived["q_io_cloud_wait_p95_ms"] = round(wait_p95 * 1000.0, 2)

    http_p99 = _histogram_quantile_if_observed(
        delta, "apf_http_request_duration_seconds", 0.99
    )
    if http_p99 is not None:
        derived["api_p99_ms"] = round(http_p99 * 1000.0, 2)

    http_samples = delta.filter("apf_http_requests_total")
    if http_samples:
        total_requests = sum(sample.value for sample in http_samples)
        if total_requests > 0:
            err_5xx = sum(
                sample.value
                for sample in http_samples
                if sample.labels_dict().get("status_code", "").startswith("5")
            )
            derived["error_rate_pct"] = round((err_5xx / total_requests) * 100.0, 4)

    if after_snap.filter("apf_pat_last_used_writes_total") or before_snap.filter(
        "apf_pat_last_used_writes_total"
    ):
        derived["pat_last_used_writes_per_300s"] = int(
            delta.sum_value("apf_pat_last_used_writes_total")
        )
    else:
        pat_gauge = after_snap.max_value("apf_pat_last_used_writes_per_300s")
        if pat_gauge is not None:
            derived["pat_last_used_writes_per_300s"] = int(pat_gauge)

    rss_before = before_snap.max_value("apf_process_rss_bytes")
    rss_after = after_snap.max_value("apf_process_rss_bytes")
    if rss_before is not None and rss_after is not None and rss_before > 0:
        rss_delta_bytes = rss_after - rss_before
        rss_drift_pct = round((rss_delta_bytes / rss_before) * 100.0, 2)
        elapsed_minutes = max(elapsed_seconds / 60.0, 1e-6)
        rss_slope = (
            0.0
            if math.isclose(rss_delta_bytes, 0.0, abs_tol=1e-9)
            else round((rss_delta_bytes / (1024.0 * 1024.0)) / elapsed_minutes, 4)
        )
        rss_monotonic = bool(
            rss_delta_bytes > 0.0
            and (
                rss_slope > tier_slo["rss_growth_slope_mb_per_min_max"]
                or rss_drift_pct >= tier_slo["rss_drift_pct_max"]
            )
        )
        derived["rss_growth_slope_mb_per_min"] = rss_slope
        derived["rss_drift_pct"] = rss_drift_pct
        derived["rss_monotonic_growth"] = rss_monotonic

    return derived


def _max_numeric(values: Sequence[Any]) -> float | None:
    """Return the maximum float among non-None numeric candidates.

    Args:
        values: Candidate metric values (may contain None).

    Returns:
        Maximum float value, or None if no candidate is numeric.
    """
    nums: list[float] = []
    for item in values:
        if item is None or isinstance(item, bool):
            continue
        if isinstance(item, (int, float)):
            nums.append(float(item))
    return max(nums) if nums else None


def _merge_live_artifacts(
    scenario_outputs: Mapping[str, dict[str, Any]],
    prom_metrics: Mapping[str, Any],
    *,
    quota_verified: bool = True,
) -> dict[str, Any]:
    """Merge real scenario outputs and Prometheus delta metrics without fabrication.

    Args:
        scenario_outputs: Parsed summary dicts keyed by scenario letter.
        prom_metrics: Metrics derived from Prometheus before/after snapshots.
        quota_verified: Whether Scenario D actually queried a quota status endpoint.

    Returns:
        Combined SLO artifact dictionary containing only observed measurements.
    """
    combined: dict[str, Any] = {}
    sc_a = scenario_outputs.get("a", {})
    sc_b = scenario_outputs.get("b", {})
    sc_c = scenario_outputs.get("c", {})
    sc_d = scenario_outputs.get("d", {})

    error_rate = _max_numeric(
        [
            sc_b.get("error_rate_pct"),
            sc_c.get("error_rate_pct"),
            prom_metrics.get("error_rate_pct"),
        ]
    )
    if error_rate is not None:
        combined["error_rate_pct"] = round(error_rate, 4)

    api_p99 = _max_numeric([sc_b.get("api_p99_ms"), prom_metrics.get("api_p99_ms")])
    if api_p99 is not None:
        combined["api_p99_ms"] = round(api_p99, 2)

    pubsub_max = _max_numeric(
        [
            sc_a.get("redis_pubsub_connections"),
            prom_metrics.get("redis_pubsub_connections"),
        ]
    )
    if pubsub_max is not None:
        combined["redis_pubsub_connections"] = int(pubsub_max)

    # Only accept Scenario C q_io_cloud_wait_p95_ms when Prometheus observed the
    # histogram series, preventing upstream 0.0 defaults from masking missing series.
    if prom_metrics.get("q_io_cloud_wait_p95_ms") is not None:
        q_wait = _max_numeric(
            [
                sc_c.get("q_io_cloud_wait_p95_ms"),
                prom_metrics.get("q_io_cloud_wait_p95_ms"),
            ]
        )
        if q_wait is not None:
            combined["q_io_cloud_wait_p95_ms"] = round(q_wait, 2)

    for key in (
        "nginx_worker_connections_errors",
        "graceful_drain_seconds",
        "reconnect_avalanche_multiplier",
    ):
        val = sc_a.get(key)
        if val is not None:
            combined[key] = val

    pat_writes = _max_numeric(
        [
            sc_b.get("pat_last_used_writes_per_300s"),
            prom_metrics.get("pat_last_used_writes_per_300s"),
        ]
    )
    if pat_writes is not None:
        combined["pat_last_used_writes_per_300s"] = int(pat_writes)

    if sc_c.get("provider_failover_ms") is not None:
        combined["provider_failover_ms"] = float(sc_c["provider_failover_ms"])

    if sc_d.get("mttr_seconds") is not None:
        combined["mttr_seconds"] = float(sc_d["mttr_seconds"])
    if quota_verified and sc_d.get("leaked_quota_slots") is not None:
        combined["leaked_quota_slots"] = int(sc_d["leaked_quota_slots"])

    for key in (
        "db_pool_timeouts",
        "eventloop_lag_p99_ms",
        "rss_growth_slope_mb_per_min",
        "rss_drift_pct",
        "rss_monotonic_growth",
    ):
        if key in prom_metrics and prom_metrics[key] is not None:
            combined[key] = prom_metrics[key]

    return combined


def run_live_suite(config: LiveRunConfig) -> int:
    """Orchestrate live loadtest scenarios, Prometheus diffs, and strict SLO gate.

    Args:
        config: Validated live run configuration.

    Returns:
        Exit code ``0`` on strict SLO PASS or ``1`` on FAIL.
    """
    secrets = _collect_secrets(
        config.jwt_token, config.metrics_token, config.hot_pat_pool
    )
    config.output_dir.mkdir(parents=True, exist_ok=True)
    tier_slo = load_tier_slo(config.tier)

    prom_before_path = config.output_dir / "prom_before.txt"
    prom_after_path = config.output_dir / "prom_after.txt"

    started_at = time.monotonic()
    before_text = _scrape_metrics_text(
        config.metrics_url,
        bearer_token=config.metrics_token,
        timeout_seconds=config.metrics_timeout_seconds,
    )
    prom_before_path.write_text(
        _redact_secrets(before_text, secrets),
        encoding="utf-8",
    )
    before_snap = parse_prometheus_text(before_text)

    scenario_outputs: dict[str, dict[str, Any]] = {}
    scenario_statuses: list[dict[str, Any]] = []
    scenarios_executed: list[str] = []
    chaos_skipped = bool("d" in config.scenarios and config.skip_chaos)

    for key in config.scenarios:
        if key == "d" and config.skip_chaos:
            scenario_statuses.append(
                {
                    "scenario": "d",
                    "status": "skipped",
                    "chaos_skipped": True,
                }
            )
            continue

        artifact_path = config.output_dir / f"scenario_{key}.json"
        if key == "a":
            cmd = ["k6", "run", str(SCRIPT_DIR / "scenario_a_sse_storm.js")]
            env = _build_child_env(config, {"SUMMARY_OUTPUT": str(artifact_path)})
        elif key == "b":
            cmd = ["k6", "run", str(SCRIPT_DIR / "scenario_b_mixed_qps.js")]
            env = _build_child_env(config, {"SUMMARY_OUTPUT": str(artifact_path)})
        elif key == "c":
            cmd = [
                sys.executable,
                str(SCRIPT_DIR / "scenario_c_async_batch_mix.py"),
                "--tier",
                config.tier,
                "--base-url",
                config.base_url,
                "--metrics-url",
                config.metrics_url,
                "--session-id",
                config.session_id,
                "--output",
                str(artifact_path),
            ]
            if config.fault_inject_url:
                cmd.extend(["--fault-inject-url", config.fault_inject_url])
            env = _build_child_env(config)
        else:
            cmd = [
                sys.executable,
                str(SCRIPT_DIR / "scenario_d_chaos_worker_kill.py"),
                "--allow-chaos",
                "--output",
                str(artifact_path),
            ]
            if config.chaos_docker_service:
                cmd.extend(["--docker-service", config.chaos_docker_service])
            elif config.chaos_target_pid is not None:
                cmd.extend(["--target-pid", str(config.chaos_target_pid)])
            if config.tool_run_status_url:
                cmd.extend(["--tool-run-status-url", config.tool_run_status_url])
            if config.batch_status_url:
                cmd.extend(["--batch-status-url", config.batch_status_url])
            if config.quota_status_url:
                cmd.extend(["--quota-status-url", config.quota_status_url])
            env = _build_child_env(config)

        summary, status_record = _run_scenario_process(
            scenario_key=key,
            cmd=cmd,
            env=env,
            artifact_path=artifact_path,
            secrets=secrets,
        )
        scenarios_executed.append(key)
        scenario_statuses.append(status_record)
        if summary is not None:
            scenario_outputs[key] = summary

    after_text = _scrape_metrics_text(
        config.metrics_url,
        bearer_token=config.metrics_token,
        timeout_seconds=config.metrics_timeout_seconds,
    )
    elapsed_seconds = max(0.0, time.monotonic() - started_at)
    prom_after_path.write_text(
        _redact_secrets(after_text, secrets),
        encoding="utf-8",
    )
    after_snap = parse_prometheus_text(after_text)

    prom_metrics = _derive_prometheus_metrics(
        before_snap, after_snap, elapsed_seconds, tier_slo
    )
    combined_artifact = _merge_live_artifacts(
        scenario_outputs,
        prom_metrics,
        quota_verified=bool(config.quota_status_url),
    )
    sanitized_artifact: dict[str, Any] = _sanitize_dict(combined_artifact, secrets)

    combined_artifact_path = config.output_dir / "combined_artifact.json"
    combined_artifact_path.write_text(
        json.dumps(sanitized_artifact, indent=2) + "\n",
        encoding="utf-8",
    )

    slo_passed, results = evaluate_artifact(
        sanitized_artifact, config.tier, strict=True
    )
    failed_scenarios = [
        str(record["scenario"])
        for record in scenario_statuses
        if record.get("status") != "skipped"
        and (
            record.get("exit_code") != 0
            or not record.get("artifact_loaded")
            or record.get("scenario_passed") is False
        )
    ]
    overall_passed = slo_passed and not failed_scenarios
    breached = [item.to_dict() for item in results if not item.passed]

    markdown = format_markdown_report(config.tier, overall_passed, results)
    if chaos_skipped:
        markdown = (
            f"{markdown}\n\n"
            "> Note: `chaos_skipped: true` (Scenario D skipped via `--skip-chaos`)."
        )
    if failed_scenarios:
        markdown = (
            f"{markdown}\n\n"
            f"> Note: Failed scenario executions: `{', '.join(failed_scenarios)}`."
        )
    markdown = _redact_secrets(markdown, secrets)

    verdict_payload: dict[str, Any] = _sanitize_dict(
        {
            "suite": "scale-observability-loadtest",
            "mode": "live",
            "tier": config.tier,
            "scenarios_requested": list(config.scenarios),
            "scenarios_executed": scenarios_executed,
            "failed_scenarios": failed_scenarios,
            "chaos_skipped": chaos_skipped,
            "verdict": "PASS" if overall_passed else "FAIL",
            "passed": overall_passed,
            "breached_count": len(breached),
            "breached": breached,
            "rules": [item.to_dict() for item in results],
            "scenario_statuses": scenario_statuses,
        },
        secrets,
    )

    (config.output_dir / "slo_report.md").write_text(markdown + "\n", encoding="utf-8")
    (config.output_dir / "slo_verdict.json").write_text(
        json.dumps(verdict_payload, indent=2) + "\n",
        encoding="utf-8",
    )

    print(markdown)
    print("")
    print(json.dumps(verdict_payload, indent=2))
    return 0 if overall_passed else 1


def run_dry_run_suite(tier: str) -> int:
    """Validate all configs, ESM scripts, dry-run scenarios, and SLO gate fixtures.

    Args:
        tier: Target scale tier profile name.

    Returns:
        Exit code ``0`` when dry-run validation passes, else ``1``.
    """
    _validate_tiers_config()

    js_checks: dict[str, str] = {}
    for rel_path in (
        "lib/auth.js",
        "scenario_a_sse_storm.js",
        "scenario_b_mixed_qps.js",
    ):
        js_checks[rel_path] = _validate_k6_esm_script(SCRIPT_DIR / rel_path)

    scenario_c = _run_python_json(
        [
            sys.executable,
            str(SCRIPT_DIR / "scenario_c_async_batch_mix.py"),
            "--tier",
            tier,
            "--dry-run",
        ]
    )
    scenario_d = _run_python_json(
        [
            sys.executable,
            str(SCRIPT_DIR / "scenario_d_chaos_worker_kill.py"),
            "--dry-run",
        ]
    )
    assert scenario_d["sigkill_dispatched"] is False

    assert run_self_test() == 0

    combined_artifact: dict[str, Any] = {
        "error_rate_pct": max(float(scenario_c.get("error_rate_pct", 0.0)), 0.01),
        "eventloop_lag_p99_ms": 14.2,
        "api_p99_ms": 96.5,
        "db_pool_timeouts": 0,
        "pat_last_used_writes_per_300s": 1,
        "redis_pubsub_connections": 2,
        "graceful_drain_seconds": 7.5,
        "reconnect_avalanche_multiplier": 1.35,
        "nginx_worker_connections_errors": 0,
        "q_io_cloud_wait_p95_ms": float(scenario_c["q_io_cloud_wait_p95_ms"]),
        "provider_failover_ms": float(scenario_c["provider_failover_ms"]),
        "rss_growth_slope_mb_per_min": 0.05,
        "rss_drift_pct": 2.8,
        "rss_monotonic_growth": False,
        "mttr_seconds": float(scenario_d["mttr_seconds"]),
        "leaked_quota_slots": int(scenario_d["leaked_quota_slots"]),
    }

    passed, results = evaluate_artifact(combined_artifact, tier)
    print(format_markdown_report(tier, passed, results))
    print("")
    print(
        json.dumps(
            {
                "suite": "scale-observability-loadtest",
                "mode": "dry-run",
                "tier": tier,
                "js_validation": js_checks,
                "scenario_c_passed": scenario_c.get("passed"),
                "scenario_d_passed": scenario_d.get("passed"),
                "slo_gate_passed": passed,
            },
            indent=2,
        )
    )
    return 0 if passed else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for run_suite.py.

    Args:
        argv: Optional argument vector override for testing.

    Returns:
        Parsed ``argparse.Namespace``.
    """
    parser = argparse.ArgumentParser(
        description="Unified AgentPictureFixer 100x Load Test & Chaos Runner"
    )
    parser.add_argument(
        "--tier",
        choices=("smoke", "10x", "50x", "100x"),
        default="smoke",
        help="Target scale tier (default: smoke)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configs, scripts, and SLO gates without live infrastructure",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="Staging API base URL (defaults to BASE_URL env var)",
    )
    parser.add_argument(
        "--metrics-url",
        default=None,
        help="Internal Prometheus /metrics URL (defaults to METRICS_URL env var)",
    )
    parser.add_argument(
        "--jwt-token",
        default=None,
        help="Bearer JWT for API calls (prefer LOADTEST_JWT env var over CLI arg)",
    )
    parser.add_argument(
        "--metrics-token",
        default=None,
        help="Bearer token for /metrics (prefer METRICS_BEARER_TOKEN env var)",
    )
    parser.add_argument(
        "--hot-pat-pool",
        default=None,
        help="Comma-separated hot PAT pool (prefer HOT_PAT_POOL env var)",
    )
    parser.add_argument(
        "--scenarios",
        default="a,b,c,d",
        help="Comma-separated subset of scenarios to run (default: a,b,c,d)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory to write scenario artifacts, Prometheus snapshots, and reports",
    )
    parser.add_argument(
        "--session-id",
        default=_DEFAULT_SESSION_ID,
        help="Target EditSession UUID for Scenario B and Scenario C",
    )
    parser.add_argument(
        "--fault-inject-url",
        default=None,
        help="Optional staging fault-injection endpoint for Scenario C failover",
    )
    parser.add_argument(
        "--allow-chaos",
        action="store_true",
        help="Explicit opt-in required before dispatching Scenario D worker SIGKILL",
    )
    parser.add_argument(
        "--skip-chaos",
        action="store_true",
        help="Explicitly skip Scenario D and mark chaos_skipped: true in verdict",
    )
    parser.add_argument(
        "--chaos-docker-service",
        default=None,
        help="Validated worker Docker container/service name for Scenario D",
    )
    parser.add_argument(
        "--chaos-target-pid",
        type=int,
        default=None,
        help="Worker OS PID (>1) to SIGKILL in Scenario D (requires --allow-chaos)",
    )
    parser.add_argument(
        "--tool-run-status-url",
        default=None,
        help="Recovery status URL for orphaned ToolRun in Scenario D",
    )
    parser.add_argument(
        "--batch-status-url",
        default=None,
        help="Recovery status URL for orphaned BatchJob in Scenario D",
    )
    parser.add_argument(
        "--quota-status-url",
        default=None,
        help="Optional user concurrency quota status URL for Scenario D",
    )
    parser.add_argument(
        "--metrics-timeout",
        type=float,
        default=5.0,
        help="HTTP timeout in seconds for Prometheus /metrics scrapes (default: 5.0)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for run_suite.py.

    Args:
        argv: Optional argument vector override for testing.

    Returns:
        Exit code: ``0`` (PASS), ``1`` (SLO FAIL / runtime error), or ``2`` (preflight).
    """
    args = parse_args(argv)
    if args.dry_run:
        return run_dry_run_suite(args.tier)

    secrets = _collect_secrets(
        str(os.getenv("LOADTEST_JWT") or args.jwt_token or ""),
        os.getenv("METRICS_BEARER_TOKEN") or args.metrics_token,
        os.getenv("HOT_PAT_POOL") or args.hot_pat_pool,
    )
    try:
        config = _validate_live_config(args)
    except PreflightError as exc:
        print(_redact_secrets(f"Preflight error: {exc}", secrets), file=sys.stderr)
        return 2

    try:
        return run_live_suite(config)
    except Exception as exc:
        print(
            _redact_secrets(f"Live suite execution failed: {exc}", secrets),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
