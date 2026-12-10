#!/usr/bin/env python3
"""Automated 10x / 50x / 100x SLO Gate evaluator for AgentPictureFixer."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib.prom_client import diff_snapshots, parse_prometheus_text  # noqa: E402


@dataclass(frozen=True)
class RuleResult:
    """Single evaluated SLO gate rule outcome."""

    metric: str
    actual: float | bool | None
    operator: str
    threshold: float | bool
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize rule result to JSON-friendly dictionary."""
        return {
            "metric": self.metric,
            "actual": self.actual,
            "operator": self.operator,
            "threshold": self.threshold,
            "passed": self.passed,
        }


def load_tier_slo(tier: str) -> dict[str, float]:
    """Load SLO thresholds for ``tier`` from config/tiers.json."""
    config_path = SCRIPT_DIR / "config" / "tiers.json"
    data = json.loads(config_path.read_text(encoding="utf-8"))
    tiers = data.get("tiers", {})
    if tier not in tiers:
        raise ValueError(f"Unknown tier '{tier}'; expected one of {sorted(tiers)}")
    return {k: float(v) for k, v in tiers[tier]["slo"].items()}


def merge_prometheus_snapshots(
    artifact: dict[str, Any],
    before_path: Path | None,
    after_path: Path | None,
) -> dict[str, Any]:
    """Enrich an artifact dictionary with metrics derived from Prometheus snapshots."""
    enriched = dict(artifact)
    if after_path is None or not after_path.is_file():
        return enriched

    after_snap = parse_prometheus_text(after_path.read_text(encoding="utf-8"))
    if before_path is not None and before_path.is_file():
        before_snap = parse_prometheus_text(before_path.read_text(encoding="utf-8"))
        delta = diff_snapshots(before_snap, after_snap)
    else:
        delta = after_snap

    if "db_pool_timeouts" not in enriched:
        enriched["db_pool_timeouts"] = int(delta.sum_value("apf_db_pool_timeout_total"))

    if "redis_pubsub_connections" not in enriched:
        pubsub_max = after_snap.max_value("apf_redis_pubsub_connections")
        if pubsub_max is not None:
            enriched["redis_pubsub_connections"] = int(pubsub_max)

    if "eventloop_lag_p99_ms" not in enriched:
        lag_p99 = delta.histogram_quantile("apf_eventloop_lag_ms", 0.99)
        if lag_p99 is not None:
            enriched["eventloop_lag_p99_ms"] = round(lag_p99, 2)

    if "q_io_cloud_wait_p95_ms" not in enriched:
        wait_p95 = delta.histogram_quantile(
            "apf_arq_queue_wait_seconds", 0.95, {"queue": "q:io_cloud"}
        )
        if wait_p95 is not None:
            enriched["q_io_cloud_wait_p95_ms"] = round(wait_p95 * 1000.0, 2)

    return enriched


def evaluate_artifact(
    artifact: dict[str, Any],
    tier: str,
    *,
    strict: bool = True,
) -> tuple[bool, list[RuleResult]]:
    """Evaluate all tiered SLO rules against a run artifact."""
    slo = load_tier_slo(tier)
    rules_spec: list[tuple[str, str, str]] = [
        ("error_rate_pct", "<", "error_rate_pct_max"),
        ("eventloop_lag_p99_ms", "<", "eventloop_lag_p99_ms_max"),
        ("api_p99_ms", "<", "api_p99_ms_max"),
        ("db_pool_timeouts", "<=", "db_pool_timeouts_max"),
        ("pat_last_used_writes_per_300s", "<=", "pat_last_used_writes_per_300s_max"),
        ("redis_pubsub_connections", "<=", "redis_pubsub_connections_max"),
        ("graceful_drain_seconds", "<=", "graceful_drain_seconds_max"),
        (
            "reconnect_avalanche_multiplier",
            "<",
            "reconnect_avalanche_multiplier_max",
        ),
        (
            "nginx_worker_connections_errors",
            "<=",
            "nginx_worker_connections_errors_max",
        ),
        ("q_io_cloud_wait_p95_ms", "<", "q_io_cloud_wait_p95_ms_max"),
        ("provider_failover_ms", "<", "provider_failover_ms_max"),
        ("rss_growth_slope_mb_per_min", "<=", "rss_growth_slope_mb_per_min_max"),
        ("rss_drift_pct", "<", "rss_drift_pct_max"),
        ("mttr_seconds", "<", "mttr_seconds_max"),
        ("leaked_quota_slots", "<=", "leaked_quota_slots_max"),
    ]

    # Accept common alias names from spec scenarios (e.g. failover_ms, error_rate).
    normalized = dict(artifact)
    if "failover_ms" in normalized and "provider_failover_ms" not in normalized:
        normalized["provider_failover_ms"] = normalized["failover_ms"]
    if "error_rate" in normalized and "error_rate_pct" not in normalized:
        raw_err = normalized["error_rate"]
        if isinstance(raw_err, str) and raw_err.endswith("%"):
            normalized["error_rate_pct"] = float(raw_err[:-1])
        else:
            normalized["error_rate_pct"] = float(raw_err)

    results: list[RuleResult] = []
    for metric_key, operator, threshold_key in rules_spec:
        threshold_val = slo[threshold_key]
        if metric_key not in normalized or normalized[metric_key] is None:
            if strict:
                results.append(
                    RuleResult(
                        metric=metric_key,
                        actual=None,
                        operator=operator,
                        threshold=threshold_val,
                        passed=False,
                    )
                )
            continue
        actual_val = float(normalized[metric_key])
        passed = (
            actual_val < threshold_val
            if operator == "<"
            else actual_val <= threshold_val
        )
        results.append(
            RuleResult(
                metric=metric_key,
                actual=actual_val,
                operator=operator,
                threshold=threshold_val,
                passed=passed,
            )
        )

    if "rss_monotonic_growth" in normalized and normalized["rss_monotonic_growth"] is not None:
        is_monotonic = bool(normalized["rss_monotonic_growth"])
        results.append(
            RuleResult(
                metric="rss_monotonic_growth",
                actual=is_monotonic,
                operator="==",
                threshold=False,
                passed=not is_monotonic,
            )
        )
    elif strict:
        results.append(
            RuleResult(
                metric="rss_monotonic_growth",
                actual=None,
                operator="==",
                threshold=False,
                passed=False,
            )
        )

    overall_passed = bool(results) and all(item.passed for item in results)
    return overall_passed, results


def format_markdown_report(
    tier: str,
    overall_passed: bool,
    results: list[RuleResult],
) -> str:
    """Render a copy-ready Markdown SLO gate table for scale-100x-plan.md."""
    verdict = "PASS" if overall_passed else "FAIL"
    lines = [
        f"## SLO Gate Report (`{tier}` tier) — **{verdict}**",
        "",
        "| Metric | Actual | Rule | Threshold | Status |",
        "| :--- | ---: | :---: | ---: | :---: |",
    ]
    for item in results:
        status_badge = "PASS" if item.passed else "FAIL"
        lines.append(
            f"| `{item.metric}` | `{item.actual}` | `{item.operator}` | "
            f"`{item.threshold}` | **{status_badge}** |"
        )
    return "\n".join(lines)


def run_self_test() -> int:
    """Verify PASS and FAIL gate invariants against spec-defined fixtures."""
    passing_fixture: dict[str, Any] = {
        "error_rate_pct": 0.02,
        "eventloop_lag_p99_ms": 18.5,
        "api_p99_ms": 112.0,
        "db_pool_timeouts": 0,
        "pat_last_used_writes_per_300s": 1,
        "redis_pubsub_connections": 3,
        "graceful_drain_seconds": 8.4,
        "reconnect_avalanche_multiplier": 1.35,
        "nginx_worker_connections_errors": 0,
        "q_io_cloud_wait_p95_ms": 180.0,
        "provider_failover_ms": 420.0,
        "rss_growth_slope_mb_per_min": 0.05,
        "rss_drift_pct": 3.2,
        "rss_monotonic_growth": False,
        "mttr_seconds": 36.2,
        "leaked_quota_slots": 0,
    }
    passed, results = evaluate_artifact(passing_fixture, "100x")
    assert passed, f"Expected passing 100x fixture to PASS, got: {results}"

    breach_cases: list[tuple[str, dict[str, Any]]] = [
        ("eventloop_lag_p99_ms", {"eventloop_lag_p99_ms": 72.0}),
        ("db_pool_timeouts", {"db_pool_timeouts": 1}),
        ("q_io_cloud_wait_p95_ms", {"q_io_cloud_wait_p95_ms": 650.0}),
        ("pat_last_used_writes_per_300s", {"pat_last_used_writes_per_300s": 12}),
        ("mttr_seconds", {"mttr_seconds": 52.0}),
        ("rss_growth_slope_mb_per_min", {"rss_growth_slope_mb_per_min": 1.4}),
        ("rss_monotonic_growth", {"rss_monotonic_growth": True}),
    ]
    for expected_metric, override in breach_cases:
        mutated = {**passing_fixture, **override}
        ok, rule_results = evaluate_artifact(mutated, "100x")
        breached = [r.metric for r in rule_results if not r.passed]
        assert not ok, f"Expected breach on {expected_metric} to FAIL"
        assert expected_metric in breached, (
            f"Expected {expected_metric} in breached list, got {breached}"
        )

    # Strict mode must reject artifacts missing required tier metrics.
    partial_ok, partial_results = evaluate_artifact({"api_p99_ms": 10.0}, "100x")
    assert not partial_ok, "Expected incomplete artifact to FAIL in strict mode"
    assert any(r.actual is None and not r.passed for r in partial_results)

    print(
        json.dumps(
            {
                "self_test": "passed",
                "verified_passing_rules": len(results),
                "verified_breach_cases": len(breach_cases) + 1,
            },
            indent=2,
        )
    )
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for slo_gate.py."""
    parser = argparse.ArgumentParser(
        description="Automated 10x/50x/100x SLO Gate evaluator"
    )
    parser.add_argument(
        "--tier",
        choices=("smoke", "10x", "50x", "100x"),
        default="100x",
        help="Target SLO tier (default: 100x)",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to JSON run artifact produced by loadtest scenarios",
    )
    parser.add_argument(
        "--prom-before",
        default=None,
        help="Optional before-run Prometheus /metrics text snapshot",
    )
    parser.add_argument(
        "--prom-after",
        default=None,
        help="Optional after-run Prometheus /metrics text snapshot",
    )
    parser.add_argument(
        "--markdown-out",
        default=None,
        help="Optional output path for Markdown report table",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional output path for JSON verdict",
    )
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="Skip missing metrics instead of failing strict SLO evaluation",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in PASS and breach regression checks",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for slo_gate.py."""
    args = parse_args(argv)
    if args.self_test:
        return run_self_test()

    if not args.input:
        raise SystemExit("Either --input <artifact.json> or --self-test is required")

    artifact = json.loads(Path(args.input).read_text(encoding="utf-8"))
    enriched = merge_prometheus_snapshots(
        artifact,
        Path(args.prom_before) if args.prom_before else None,
        Path(args.prom_after) if args.prom_after else None,
    )
    overall_passed, results = evaluate_artifact(
        enriched, args.tier, strict=not args.allow_missing
    )
    breached = [item.to_dict() for item in results if not item.passed]

    verdict_payload = {
        "tier": args.tier,
        "verdict": "PASS" if overall_passed else "FAIL",
        "passed": overall_passed,
        "breached_count": len(breached),
        "breached": breached,
        "rules": [item.to_dict() for item in results],
    }
    markdown = format_markdown_report(args.tier, overall_passed, results)

    print(markdown)
    print("")
    print(json.dumps(verdict_payload, indent=2))

    if args.markdown_out:
        Path(args.markdown_out).write_text(markdown + "\n", encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(verdict_payload, indent=2) + "\n", encoding="utf-8"
        )
    return 0 if overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
