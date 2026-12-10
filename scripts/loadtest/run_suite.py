#!/usr/bin/env python3
"""Unified CLI runner for AgentPictureFixer 100x loadtest & chaos suite."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from slo_gate import evaluate_artifact, format_markdown_report, run_self_test  # noqa: E402


def _validate_tiers_config() -> dict[str, Any]:
    """Validate config/tiers.json contains all required tier profiles and SLO keys."""
    config_path = SCRIPT_DIR / "config" / "tiers.json"
    data = json.loads(config_path.read_text(encoding="utf-8"))
    tiers = data.get("tiers", {})
    required_tiers = {"smoke", "10x", "50x", "100x"}
    missing = required_tiers - set(tiers)
    if missing:
        raise ValueError(f"tiers.json missing required tiers: {sorted(missing)}")
    return dict(data)


def _validate_k6_esm_script(script_path: Path) -> str:
    """Validate a k6 ES module script via k6 inspect or node --input-type=module --check."""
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
    """Run a child Python loadtest script and parse its JSON stdout."""
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return dict(json.loads(proc.stdout))


def run_dry_run_suite(tier: str) -> int:
    """Validate all configs, ESM scripts, dry-run scenarios, and SLO gate fixtures."""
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
    """Parse CLI arguments for run_suite.py."""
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
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for run_suite.py."""
    args = parse_args(argv)
    if args.dry_run:
        return run_dry_run_suite(args.tier)

    print(
        "Live suite execution requires k6, staging BASE_URL, internal METRICS_URL, "
        "and explicit --allow-chaos for Scenario D. See docs/testing/scale-100x-plan.md "
        "for the full staging runbook, or pass --dry-run for local/CI validation.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
