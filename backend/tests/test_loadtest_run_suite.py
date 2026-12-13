"""Offline unit tests for scripts/loadtest/run_suite.py."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

SCRIPT_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "loadtest" / "run_suite.py"
)

_PROM_BEFORE_TEXT = """\
# HELP apf_db_pool_timeout_total DB pool timeouts
# TYPE apf_db_pool_timeout_total counter
apf_db_pool_timeout_total 0
# HELP apf_redis_pubsub_connections Redis Pub/Sub physical connections
# TYPE apf_redis_pubsub_connections gauge
apf_redis_pubsub_connections{node_id="api-1"} 2
# HELP apf_eventloop_lag_ms Event loop lag histogram in ms
# TYPE apf_eventloop_lag_ms histogram
apf_eventloop_lag_ms_bucket{le="10"} 10
apf_eventloop_lag_ms_bucket{le="25"} 20
apf_eventloop_lag_ms_bucket{le="50"} 20
apf_eventloop_lag_ms_bucket{le="+Inf"} 20
# HELP apf_arq_queue_wait_seconds ARQ queue wait seconds
# TYPE apf_arq_queue_wait_seconds histogram
apf_arq_queue_wait_seconds_bucket{queue="q:io_cloud",le="0.1"} 5
apf_arq_queue_wait_seconds_bucket{queue="q:io_cloud",le="0.25"} 10
apf_arq_queue_wait_seconds_bucket{queue="q:io_cloud",le="0.5"} 10
apf_arq_queue_wait_seconds_bucket{queue="q:io_cloud",le="+Inf"} 10
# HELP apf_http_request_duration_seconds HTTP latency seconds
# TYPE apf_http_request_duration_seconds histogram
apf_http_request_duration_seconds_bucket{le="0.05"} 50
apf_http_request_duration_seconds_bucket{le="0.1"} 100
apf_http_request_duration_seconds_bucket{le="0.25"} 100
apf_http_request_duration_seconds_bucket{le="+Inf"} 100
# HELP apf_http_requests_total HTTP request counter
# TYPE apf_http_requests_total counter
apf_http_requests_total{method="GET",status_code="200"} 100
apf_http_requests_total{method="GET",status_code="500"} 0
# HELP apf_pat_last_used_writes_total PAT last_used_at DB writes
# TYPE apf_pat_last_used_writes_total counter
apf_pat_last_used_writes_total 0
# HELP apf_process_rss_bytes Process RSS bytes
# TYPE apf_process_rss_bytes gauge
apf_process_rss_bytes{role="api"} 209715200
"""


def _build_prom_after(
    *,
    db_timeouts: int = 0,
    rss_bytes: int = 211812352,
    err_500: int = 0,
    pat_writes: int = 1,
) -> str:
    """Build synthetic post-run Prometheus text exposition payload.

    Args:
        db_timeouts: Cumulative ``apf_db_pool_timeout_total`` value.
        rss_bytes: Post-run ``apf_process_rss_bytes`` value.
        err_500: Cumulative HTTP 500 counter value.
        pat_writes: Cumulative ``apf_pat_last_used_writes_total`` value.

    Returns:
        Prometheus text exposition string.
    """
    return f"""\
# HELP apf_db_pool_timeout_total DB pool timeouts
# TYPE apf_db_pool_timeout_total counter
apf_db_pool_timeout_total {db_timeouts}
# HELP apf_redis_pubsub_connections Redis Pub/Sub physical connections
# TYPE apf_redis_pubsub_connections gauge
apf_redis_pubsub_connections{{node_id="api-1"}} 2
# HELP apf_eventloop_lag_ms Event loop lag histogram in ms
# TYPE apf_eventloop_lag_ms histogram
apf_eventloop_lag_ms_bucket{{le="10"}} 50
apf_eventloop_lag_ms_bucket{{le="25"}} 120
apf_eventloop_lag_ms_bucket{{le="50"}} 120
apf_eventloop_lag_ms_bucket{{le="+Inf"}} 120
# HELP apf_arq_queue_wait_seconds ARQ queue wait seconds
# TYPE apf_arq_queue_wait_seconds histogram
apf_arq_queue_wait_seconds_bucket{{queue="q:io_cloud",le="0.1"}} 45
apf_arq_queue_wait_seconds_bucket{{queue="q:io_cloud",le="0.25"}} 110
apf_arq_queue_wait_seconds_bucket{{queue="q:io_cloud",le="0.5"}} 110
apf_arq_queue_wait_seconds_bucket{{queue="q:io_cloud",le="+Inf"}} 110
# HELP apf_http_request_duration_seconds HTTP latency seconds
# TYPE apf_http_request_duration_seconds histogram
apf_http_request_duration_seconds_bucket{{le="0.05"}} 800
apf_http_request_duration_seconds_bucket{{le="0.1"}} 1100
apf_http_request_duration_seconds_bucket{{le="0.25"}} 1100
apf_http_request_duration_seconds_bucket{{le="+Inf"}} 1100
# HELP apf_http_requests_total HTTP request counter
# TYPE apf_http_requests_total counter
apf_http_requests_total{{method="GET",status_code="200"}} 1100
apf_http_requests_total{{method="GET",status_code="500"}} {err_500}
# HELP apf_pat_last_used_writes_total PAT last_used_at DB writes
# TYPE apf_pat_last_used_writes_total counter
apf_pat_last_used_writes_total {pat_writes}
# HELP apf_process_rss_bytes Process RSS bytes
# TYPE apf_process_rss_bytes gauge
apf_process_rss_bytes{{role="api"}} {rss_bytes}
"""


def _load_module() -> ModuleType:
    """Dynamically load scripts/loadtest/run_suite.py as a module.

    Returns:
        Loaded ``run_suite`` module object.
    """
    spec = importlib.util.spec_from_file_location("loadtest_run_suite", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _clear_live_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove live loadtest environment variables for isolated test execution.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
    """
    for env_key in (
        "BASE_URL",
        "METRICS_URL",
        "LOADTEST_JWT",
        "JWT_TOKEN",
        "METRICS_BEARER_TOKEN",
        "HOT_PAT_POOL",
    ):
        monkeypatch.delenv(env_key, raising=False)


def _install_live_fakes(
    monkeypatch: pytest.MonkeyPatch,
    mod: ModuleType,
    *,
    prom_after_text: str | None = None,
    scenario_b_overrides: dict[str, Any] | None = None,
    scenario_b_exit_code: int = 0,
    echo_secret_in_stderr: str | None = None,
) -> list[dict[str, Any]]:
    """Patch k6 lookup, Prometheus scraping, monotonic clock, and subprocess runner.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
        mod: Loaded ``run_suite`` module.
        prom_after_text: Optional custom Prometheus after-run exposition text.
        scenario_b_overrides: Optional overrides for Scenario B summary JSON.
        scenario_b_exit_code: Simulated exit code for Scenario B k6 process.
        echo_secret_in_stderr: Optional secret string injected into fake stderr.

    Returns:
        List of captured subprocess invocation records.
    """
    calls: list[dict[str, Any]] = []
    scrapes = [
        _PROM_BEFORE_TEXT,
        prom_after_text if prom_after_text is not None else _build_prom_after(),
    ]
    clock_ticks = iter([1000.0, 1600.0])

    monkeypatch.setattr(
        mod.shutil,
        "which",
        lambda binary: "/usr/local/bin/k6" if binary == "k6" else None,
    )
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(clock_ticks))

    def fake_scrape(
        metrics_url: str,
        *,
        bearer_token: str | None = None,
        timeout_seconds: float = 5.0,
    ) -> str:
        _ = (metrics_url, bearer_token, timeout_seconds)
        return scrapes.pop(0)

    monkeypatch.setattr(mod, "_scrape_metrics_text", fake_scrape)

    def fake_subprocess_run(
        cmd: list[str],
        *,
        check: bool = False,
        capture_output: bool = False,
        text: bool = False,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        _ = (check, capture_output, text)
        calls.append({"cmd": list(cmd), "env": dict(env or {})})
        joined = " ".join(cmd)
        stderr_text = ""

        if "scenario_a_sse_storm.js" in joined:
            payload: dict[str, Any] = {
                "scenario": "scenario_a_sse_storm",
                "tier": "smoke",
                "target_sse_connections": 25,
                "nginx_worker_connections_errors": 0,
                "graceful_drain_seconds": 6.4,
                "redis_pubsub_connections": 2,
                "reconnect_avalanche_multiplier": 1.25,
            }
            out_path = Path((env or {})["SUMMARY_OUTPUT"])
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(payload), stderr=""
            )

        if "scenario_b_mixed_qps.js" in joined:
            payload = {
                "scenario": "scenario_b_mixed_qps",
                "tier": "smoke",
                "target_qps": 20,
                "api_p99_ms": 94.2,
                "error_rate_pct": 0.02,
            }
            if scenario_b_overrides:
                payload.update(scenario_b_overrides)
            out_path = Path((env or {})["SUMMARY_OUTPUT"])
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            if echo_secret_in_stderr:
                stderr_text = f"simulated k6 warning with {echo_secret_in_stderr}"
            return subprocess.CompletedProcess(
                cmd,
                scenario_b_exit_code,
                stdout=json.dumps(payload),
                stderr=stderr_text,
            )

        if "scenario_c_async_batch_mix.py" in joined:
            payload = {
                "scenario": "scenario_c_async_batch_mix",
                "mode": "live",
                "tier": "smoke",
                "q_io_cloud_wait_p95_ms": 180.5,
                "provider_failover_ms": 410.0,
                "error_rate_pct": 0.0,
                "passed": True,
            }
            out_idx = cmd.index("--output") + 1
            Path(cmd[out_idx]).write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(payload), stderr=""
            )

        if "scenario_d_chaos_worker_kill.py" in joined:
            payload = {
                "scenario": "scenario_d_chaos_worker_kill",
                "mode": "live-chaos",
                "allow_chaos": True,
                "sigkill_dispatched": True,
                "mttr_seconds": 35.4,
                "leaked_quota_slots": 0,
                "passed": True,
            }
            out_idx = cmd.index("--output") + 1
            Path(cmd[out_idx]).write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(payload), stderr=""
            )

        raise AssertionError(f"Unexpected subprocess command: {cmd}")

    monkeypatch.setattr(mod.subprocess, "run", fake_subprocess_run)
    return calls


def test_dry_run_regression(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify --dry-run remains 100% backward compatible with CI loadtest-gate."""
    _clear_live_env(monkeypatch)
    mod = _load_module()

    rc = mod.main(["--tier", "smoke", "--dry-run"])
    assert rc == 0

    stdout = capsys.readouterr().out
    json_start = stdout.rfind("\n{")
    assert json_start != -1
    summary = json.loads(stdout[json_start + 1 :])
    assert summary["mode"] == "dry-run"
    assert summary["tier"] == "smoke"
    assert summary["scenario_c_passed"] is True
    assert summary["scenario_d_passed"] is True
    assert summary["slo_gate_passed"] is True


def test_live_preflight_fail_closed_missing_urls_and_k6(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify live mode fails closed with rc=2 when URLs or k6 binary are missing."""
    _clear_live_env(monkeypatch)
    mod = _load_module()

    # Running without --dry-run and without URLs must return rc=2.
    assert mod.main([]) == 2
    assert "BASE_URL" in capsys.readouterr().err

    # Missing METRICS_URL must also return rc=2.
    assert mod.main(["--base-url", "https://staging.example.com"]) == 2
    assert "METRICS_URL" in capsys.readouterr().err

    # Missing k6 binary when scenarios include a or b must return rc=2.
    monkeypatch.setattr(mod.shutil, "which", lambda _binary: None)
    rc = mod.main(
        [
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b",
        ]
    )
    assert rc == 2
    assert "k6" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad_args",
    [
        [
            "--base-url",
            "file:///etc/passwd",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "c",
        ],
        [
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "ftp://api:8000/metrics",
            "--scenarios",
            "c",
        ],
        [
            "--base-url",
            "https://user:secret@staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "c",
        ],
        [
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--fault-inject-url",
            "javascript:alert(1)",
            "--scenarios",
            "c",
        ],
    ],
)
def test_live_rejects_invalid_url_schemes_and_embedded_creds(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    bad_args: list[str],
) -> None:
    """Verify strict http/https URL whitelist rejects disallowed schemes with rc=2."""
    _clear_live_env(monkeypatch)
    mod = _load_module()

    rc = mod.main(bad_args)
    assert rc == 2
    err = capsys.readouterr().err
    assert "Preflight error" in err


def test_chaos_safety_gate_blocks_unconfirmed_or_unsafe_targets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify Scenario D never dispatches SIGKILL without valid --allow-chaos inputs."""
    _clear_live_env(monkeypatch)
    mod = _load_module()

    def _forbidden_run(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("subprocess.run must never be called on preflight failure")

    monkeypatch.setattr(mod.subprocess, "run", _forbidden_run)

    base_args = [
        "--base-url",
        "https://staging.example.com",
        "--metrics-url",
        "http://api:8000/metrics",
        "--scenarios",
        "d",
        "--output-dir",
        str(tmp_path),
    ]

    # 1. Missing --allow-chaos and --skip-chaos -> blocked (rc=2).
    assert mod.main(base_args) == 2

    # 2. Conflicting --allow-chaos + --skip-chaos -> blocked (rc=2).
    assert mod.main([*base_args, "--allow-chaos", "--skip-chaos"]) == 2

    # 3. --allow-chaos without target -> blocked (rc=2).
    assert mod.main([*base_args, "--allow-chaos"]) == 2

    # 4. --allow-chaos with non-worker Docker container -> blocked (rc=2).
    assert (
        mod.main(
            [
                *base_args,
                "--allow-chaos",
                "--chaos-docker-service",
                "postgres",
                "--tool-run-status-url",
                "https://staging.example.com/api/tool-runs/1",
            ]
        )
        == 2
    )

    # 5. --allow-chaos with unsafe PID (self/parent/1) -> blocked (rc=2).
    for unsafe_pid in (1, os.getpid(), os.getppid()):
        assert (
            mod.main(
                [
                    *base_args,
                    "--allow-chaos",
                    "--chaos-target-pid",
                    str(unsafe_pid),
                    "--tool-run-status-url",
                    "https://staging.example.com/api/tool-runs/1",
                ]
            )
            == 2
        )

    # 6. --allow-chaos with valid worker target but missing status URLs -> rc=2.
    assert (
        mod.main(
            [
                *base_args,
                "--allow-chaos",
                "--chaos-docker-service",
                "apf-worker-io-cloud",
            ]
        )
        == 2
    )


def test_skip_chaos_marks_report_and_does_not_fabricate_passing_metrics(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify --skip-chaos skips Scenario D without fabricating mttr/quota metrics."""
    _clear_live_env(monkeypatch)
    mod = _load_module()
    calls = _install_live_fakes(monkeypatch, mod)

    rc = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--skip-chaos",
            "--output-dir",
            str(tmp_path),
        ]
    )

    # Strict slo_gate must FAIL (rc=1) because chaos metrics are genuinely missing.
    assert rc == 1
    assert all(
        "scenario_d_chaos_worker_kill.py" not in " ".join(c["cmd"]) for c in calls
    )

    combined = json.loads((tmp_path / "combined_artifact.json").read_text("utf-8"))
    assert "mttr_seconds" not in combined
    assert "leaked_quota_slots" not in combined

    verdict = json.loads((tmp_path / "slo_verdict.json").read_text("utf-8"))
    assert verdict["chaos_skipped"] is True
    assert verdict["verdict"] == "FAIL"
    breached_metrics = {item["metric"] for item in verdict["breached"]}
    assert {"mttr_seconds", "leaked_quota_slots"}.issubset(breached_metrics)

    report_md = (tmp_path / "slo_report.md").read_text("utf-8")
    assert "chaos_skipped: true" in report_md


def test_live_full_orchestration_passes_and_persists_all_artifacts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify full live a,b,c,d orchestration aggregates metrics and returns rc=0."""
    _clear_live_env(monkeypatch)
    mod = _load_module()
    calls = _install_live_fakes(monkeypatch, mod)

    rc = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--allow-chaos",
            "--chaos-docker-service",
            "apf-worker-io-cloud",
            "--tool-run-status-url",
            "https://staging.example.com/api/tool-runs/run-1",
            "--batch-status-url",
            "https://staging.example.com/api/batch/batch-1",
            "--quota-status-url",
            "https://staging.example.com/api/quota/active",
            "--output-dir",
            str(tmp_path),
        ]
    )

    assert rc == 0
    assert len(calls) == 4

    expected_files = (
        "prom_before.txt",
        "prom_after.txt",
        "scenario_a.json",
        "scenario_b.json",
        "scenario_c.json",
        "scenario_d.json",
        "combined_artifact.json",
        "slo_report.md",
        "slo_verdict.json",
    )
    for filename in expected_files:
        assert (tmp_path / filename).is_file(), f"Missing artifact: {filename}"

    verdict = json.loads((tmp_path / "slo_verdict.json").read_text("utf-8"))
    assert verdict["mode"] == "live"
    assert verdict["verdict"] == "PASS"
    assert verdict["passed"] is True
    assert verdict["chaos_skipped"] is False
    assert verdict["breached_count"] == 0
    assert len(verdict["rules"]) == 16


def test_live_orchestration_fails_on_slo_breach_from_prometheus_or_scenario(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify any SLO breach (DB pool timeout, API P99, or RSS growth) returns rc=1."""
    _clear_live_env(monkeypatch)
    mod = _load_module()

    # Case 1: Prometheus delta reports 1 DB PoolTimeoutError + RSS drift breach.
    out_prom = tmp_path / "prom_breach"
    _install_live_fakes(
        monkeypatch,
        mod,
        prom_after_text=_build_prom_after(
            db_timeouts=1,
            rss_bytes=272629760,  # +60 MiB (+30% drift, 6 MiB/min slope)
        ),
    )
    rc_prom = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--allow-chaos",
            "--chaos-docker-service",
            "apf-worker-io-cloud",
            "--tool-run-status-url",
            "https://staging.example.com/api/tool-runs/run-1",
            "--output-dir",
            str(out_prom),
        ]
    )
    assert rc_prom == 1
    verdict_prom = json.loads((out_prom / "slo_verdict.json").read_text("utf-8"))
    breached_prom = {item["metric"] for item in verdict_prom["breached"]}
    assert "db_pool_timeouts" in breached_prom
    assert "rss_growth_slope_mb_per_min" in breached_prom
    assert "rss_drift_pct" in breached_prom
    assert "rss_monotonic_growth" in breached_prom

    # Case 2: Scenario B k6 exits 99 with api_p99_ms breach -> report still persisted.
    out_k6 = tmp_path / "k6_breach"
    _install_live_fakes(
        monkeypatch,
        mod,
        scenario_b_overrides={"api_p99_ms": 240.5},
        scenario_b_exit_code=99,
    )
    rc_k6 = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--allow-chaos",
            "--chaos-docker-service",
            "apf-worker-io-cloud",
            "--tool-run-status-url",
            "https://staging.example.com/api/tool-runs/run-1",
            "--output-dir",
            str(out_k6),
        ]
    )
    assert rc_k6 == 1
    verdict_k6 = json.loads((out_k6 / "slo_verdict.json").read_text("utf-8"))
    breached_k6 = {item["metric"] for item in verdict_k6["breached"]}
    assert "api_p99_ms" in breached_k6


def test_zero_token_leakage_in_argv_console_and_persisted_artifacts(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify JWT, metrics token, and hot PATs never leak to argv, logs, or files."""
    _clear_live_env(monkeypatch)
    jwt_secret = "jwt_ultra_secret_token_alpha_999"
    metrics_secret = "metrics_ultra_secret_bearer_beta_888"
    pat_one = "ast_hot_secret_pool_one_777"
    pat_two = "ast_hot_secret_pool_two_666"
    pat_pool = f"{pat_one},{pat_two}"

    monkeypatch.setenv("LOADTEST_JWT", jwt_secret)
    monkeypatch.setenv("METRICS_BEARER_TOKEN", metrics_secret)
    monkeypatch.setenv("HOT_PAT_POOL", pat_pool)

    mod = _load_module()
    # Place secret right across the 500-char stderr truncation boundary.
    boundary_padding = "x" * 490
    calls = _install_live_fakes(
        monkeypatch,
        mod,
        scenario_b_exit_code=99,
        echo_secret_in_stderr=(
            f"{boundary_padding}{jwt_secret} {metrics_secret} {pat_one}"
        ),
    )

    rc = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--allow-chaos",
            "--chaos-docker-service",
            "apf-worker-io-cloud",
            "--tool-run-status-url",
            "https://staging.example.com/api/tool-runs/run-1",
            "--quota-status-url",
            "https://staging.example.com/api/quota/active",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert rc == 1

    all_secrets = (jwt_secret, metrics_secret, pat_one, pat_two)

    # 1. Secrets must be passed via child env, NEVER via child command-line argv.
    for call in calls:
        cmd_joined = " ".join(call["cmd"])
        for secret in all_secrets:
            assert secret not in cmd_joined
        assert call["env"].get("JWT_TOKEN") == jwt_secret
        assert call["env"].get("METRICS_BEARER_TOKEN") == metrics_secret
        assert call["env"].get("HOT_PAT_POOL") == pat_pool

    # 2. Secrets must never appear in stdout or stderr (not even a partial prefix).
    captured = capsys.readouterr()
    for secret in all_secrets:
        assert secret not in captured.out
        assert secret not in captured.err
    assert jwt_secret[:12] not in captured.out
    assert jwt_secret[:12] not in captured.err

    # 3. Secrets must never appear in any file written to --output-dir.
    for artifact_file in tmp_path.rglob("*"):
        if artifact_file.is_file():
            content = artifact_file.read_text(encoding="utf-8")
            for secret in all_secrets:
                assert secret not in content, (
                    f"Secret leaked in persisted artifact {artifact_file.name}"
                )
            assert jwt_secret[:12] not in content


def test_missing_prom_series_and_unverified_quota_fail_strict_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify missing DB timeout series or unverified quota never default to 0 PASS."""
    _clear_live_env(monkeypatch)
    mod = _load_module()

    before_without_db = "\n".join(
        line
        for line in _PROM_BEFORE_TEXT.splitlines()
        if "apf_db_pool_timeout_total" not in line
    )
    after_without_db = "\n".join(
        line
        for line in _build_prom_after().splitlines()
        if "apf_db_pool_timeout_total" not in line
    )

    _install_live_fakes(monkeypatch, mod, prom_after_text=after_without_db)
    scrapes = [before_without_db, after_without_db]
    monkeypatch.setattr(
        mod,
        "_scrape_metrics_text",
        lambda *_a, **_kw: scrapes.pop(0),
    )

    rc = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--allow-chaos",
            "--chaos-docker-service",
            "apf-worker-io-cloud",
            "--tool-run-status-url",
            "https://staging.example.com/api/tool-runs/run-1",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert rc == 1
    verdict = json.loads((tmp_path / "slo_verdict.json").read_text("utf-8"))
    breached = {item["metric"] for item in verdict["breached"]}
    assert "db_pool_timeouts" in breached
    assert "leaked_quota_slots" in breached


def test_crashed_child_scenario_fails_even_if_prometheus_backfills_metrics(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify a crashed scenario cannot exit 0 via Prometheus metric backfill."""
    _clear_live_env(monkeypatch)
    mod = _load_module()
    _install_live_fakes(monkeypatch, mod)

    orig_run = mod.subprocess.run

    def fake_run_with_b_crash(
        cmd: list[str],
        *,
        check: bool = False,
        capture_output: bool = False,
        text: bool = False,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if "scenario_b_mixed_qps.js" in " ".join(cmd):
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="k6 crashed before summary"
            )
        return orig_run(
            cmd,
            check=check,
            capture_output=capture_output,
            text=text,
            env=env,
        )

    monkeypatch.setattr(mod.subprocess, "run", fake_run_with_b_crash)

    rc = mod.main(
        [
            "--tier",
            "smoke",
            "--base-url",
            "https://staging.example.com",
            "--metrics-url",
            "http://api:8000/metrics",
            "--scenarios",
            "a,b,c,d",
            "--allow-chaos",
            "--chaos-docker-service",
            "apf-worker-io-cloud",
            "--tool-run-status-url",
            "https://staging.example.com/api/tool-runs/run-1",
            "--quota-status-url",
            "https://staging.example.com/api/quota/active",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert rc == 1
    verdict = json.loads((tmp_path / "slo_verdict.json").read_text("utf-8"))
    assert verdict["verdict"] == "FAIL"
    assert "b" in verdict["failed_scenarios"]
