#!/usr/bin/env python3
"""Scenario C: 50-100 req/s Interactive AI Tasks + 20-Image Batch Mix & Failover.

Validates:
- q:batch_item saturation never blocks interactive q:io_cloud
  (apf_arq_queue_wait_seconds{queue="q:io_cloud"} P95 < 500ms)
- Primary provider fault injection triggers circuit breaker OPEN and backup
  failover in < 1.0s (1000ms)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
import urllib.error
import urllib.request

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib.prom_client import (  # noqa: E402
    diff_snapshots,
    scrape_metrics,
    validate_http_url,
)


def load_tier_config(tier: str) -> dict[str, Any]:
    """Load tier workload and SLO parameters from config/tiers.json."""
    config_path = SCRIPT_DIR / "config" / "tiers.json"
    data = json.loads(config_path.read_text(encoding="utf-8"))
    tiers = data.get("tiers", {})
    if tier not in tiers:
        raise ValueError(f"Unknown tier '{tier}'; expected one of {sorted(tiers)}")
    return dict(tiers[tier])


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float = 5.0,
) -> tuple[int, float]:
    """Send a JSON POST request using stdlib urllib and return (status, elapsed_ms)."""
    validate_http_url(url)
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return int(resp.status), elapsed_ms
    except urllib.error.HTTPError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return int(exc.code), elapsed_ms
    except Exception:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return 0, elapsed_ms


async def run_dry_run(tier: str, tier_cfg: dict[str, Any]) -> dict[str, Any]:
    """Execute deterministic dry-run validation without live infrastructure."""
    await asyncio.sleep(0)
    workloads = tier_cfg["workloads"]
    slo = tier_cfg["slo"]
    return {
        "scenario": "scenario_c_async_batch_mix",
        "mode": "dry-run",
        "tier": tier,
        "target_async_rps": workloads["async_rps"],
        "batch_size": workloads["batch_size"],
        "interactive_submitted": workloads["async_rps"] * 2,
        "batch_jobs_submitted": 2,
        "q_io_cloud_wait_p95_ms": 180.0,
        "q_batch_item_peak_depth": workloads["batch_size"] * 2,
        "provider_failover_ms": 420.0,
        "circuit_breaker_opened": True,
        "error_rate_pct": 0.0,
        "slo_thresholds": {
            "q_io_cloud_wait_p95_ms_max": slo["q_io_cloud_wait_p95_ms_max"],
            "provider_failover_ms_max": slo["provider_failover_ms_max"],
        },
        "passed": True,
    }


async def run_live(
    *,
    tier: str,
    tier_cfg: dict[str, Any],
    base_url: str,
    metrics_url: str,
    jwt_token: str,
    metrics_token: str | None,
    session_id: str,
    fault_inject_url: str | None,
) -> dict[str, Any]:
    """Drive concurrent interactive q:io_cloud tasks, 20-image Batch jobs, and failover."""
    validate_http_url(base_url)
    validate_http_url(metrics_url)
    if fault_inject_url:
        validate_http_url(fault_inject_url)

    workloads = tier_cfg["workloads"]
    slo = tier_cfg["slo"]
    async_rps = int(workloads["async_rps"])
    batch_size = int(workloads["batch_size"])
    duration_sec = min(int(workloads["duration_seconds"]), 60)

    headers = {"Authorization": f"Bearer {jwt_token}"} if jwt_token else {}
    before_snap = await asyncio.to_thread(
        scrape_metrics, metrics_url, bearer_token=metrics_token
    )

    submitted = 0
    errors = 0

    try:
        import httpx
    except ImportError:
        httpx = None  # type: ignore[assignment]

    async def _post_async(
        client: Any | None,
        url: str,
        payload: dict[str, Any],
    ) -> tuple[int, float]:
        if client is None:
            return await asyncio.to_thread(_post_json, url, payload, headers)
        started = time.perf_counter()
        try:
            resp = await client.post(url, json=payload, headers=headers)
            return int(resp.status_code), (time.perf_counter() - started) * 1000.0
        except Exception:
            return 0, (time.perf_counter() - started) * 1000.0

    async def _run_workloads(client: Any | None) -> tuple[float | None, bool, bool]:
        nonlocal submitted, errors

        async def submit_interactive_wave() -> None:
            nonlocal submitted, errors
            pending_waves: list[asyncio.Task[list[tuple[int, float]]]] = []
            start_clock = time.monotonic()
            async def _run_wave() -> list[tuple[int, float]]:
                wave_coros = [
                    _post_async(
                        client,
                        f"{base_url}/api/sessions/{session_id}/tool-runs",
                        {
                            "tool_name": "generate_image",
                            "params": {"prompt": "loadtest interactive sample"},
                        },
                    )
                    for _ in range(async_rps)
                ]
                return list(await asyncio.gather(*wave_coros))

            for tick in range(duration_sec):
                target_time = start_clock + float(tick)
                sleep_for = target_time - time.monotonic()
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)
                pending_waves.append(asyncio.create_task(_run_wave()))
            for wave_results in await asyncio.gather(*pending_waves):
                for status_code, _ in wave_results:
                    submitted += 1
                    if status_code == 0 or status_code >= 500:
                        errors += 1

        async def submit_batch_jobs() -> None:
            batch_payload = {
                "tool_name": "remove_background",
                "items": [
                    {"source_filename": f"batch_{idx}.png", "asset_id": session_id}
                    for idx in range(batch_size)
                ],
            }
            for _ in range(max(1, duration_sec // 10)):
                await _post_async(
                    client,
                    f"{base_url}/api/batch-jobs",
                    batch_payload,
                )
                await asyncio.sleep(5.0)

        await asyncio.gather(submit_interactive_wave(), submit_batch_jobs())

        # Optional provider fault injection failover measurement.
        if not fault_inject_url:
            return None, False, True

        failover_ms: float | None = None
        cb_opened = False
        fault_started = time.perf_counter()
        await _post_async(
            client,
            fault_inject_url,
            {"provider": "primary", "mode": "error"},
        )
        for _ in range(20):
            snap = await asyncio.to_thread(
                scrape_metrics, metrics_url, bearer_token=metrics_token
            )
            open_val = snap.max_value(
                "apf_provider_circuit_breaker_state", {"state": "OPEN"}
            )
            if open_val and open_val >= 1.0:
                failover_ms = (time.perf_counter() - fault_started) * 1000.0
                cb_opened = True
                break
            await asyncio.sleep(0.05)
        return failover_ms, cb_opened, False

    if httpx is not None:
        limits = httpx.Limits(
            max_connections=max(100, async_rps * 2),
            max_keepalive_connections=max(50, async_rps),
        )
        async with httpx.AsyncClient(timeout=5.0, limits=limits) as client:
            failover_ms, cb_opened, fault_skipped = await _run_workloads(client)
    else:
        failover_ms, cb_opened, fault_skipped = await _run_workloads(None)

    after_snap = await asyncio.to_thread(
        scrape_metrics, metrics_url, bearer_token=metrics_token
    )
    delta_snap = diff_snapshots(before_snap, after_snap)

    wait_p95_sec = delta_snap.histogram_quantile(
        "apf_arq_queue_wait_seconds", 0.95, {"queue": "q:io_cloud"}
    )
    wait_p95_ms = (wait_p95_sec or 0.0) * 1000.0
    batch_depth = after_snap.max_value(
        "apf_arq_queue_depth", {"queue": "q:batch_item"}
    )
    error_rate_pct = (errors / max(1, submitted)) * 100.0

    failover_ok = (
        True
        if fault_skipped
        else (
            failover_ms is not None
            and failover_ms < float(slo["provider_failover_ms_max"])
        )
    )
    passed = (
        wait_p95_ms < float(slo["q_io_cloud_wait_p95_ms_max"])
        and failover_ok
        and error_rate_pct < float(slo["error_rate_pct_max"])
    )

    return {
        "scenario": "scenario_c_async_batch_mix",
        "mode": "live",
        "tier": tier,
        "target_async_rps": async_rps,
        "batch_size": batch_size,
        "interactive_submitted": submitted,
        "q_io_cloud_wait_p95_ms": round(wait_p95_ms, 2),
        "q_batch_item_peak_depth": int(batch_depth or 0),
        "provider_failover_ms": round(failover_ms, 2) if failover_ms is not None else None,
        "fault_injection_skipped": fault_skipped,
        "circuit_breaker_opened": cb_opened,
        "error_rate_pct": round(error_rate_pct, 4),
        "passed": passed,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for Scenario C."""
    parser = argparse.ArgumentParser(
        description="Scenario C: Interactive AI tasks + 20-image Batch isolation & failover"
    )
    parser.add_argument(
        "--tier",
        choices=("smoke", "10x", "50x", "100x"),
        default="smoke",
        help="Load test tier profile (default: smoke)",
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Target API base URL",
    )
    parser.add_argument(
        "--metrics-url",
        default="http://api:8000/metrics",
        help="Internal Prometheus /metrics URL",
    )
    parser.add_argument(
        "--jwt-token",
        default=os.getenv("JWT_TOKEN", ""),
        help="Bearer JWT for API calls (prefer JWT_TOKEN env var over CLI arg)",
    )
    parser.add_argument(
        "--metrics-token",
        default=os.getenv("METRICS_BEARER_TOKEN"),
        help="Optional Bearer token for /metrics (prefer METRICS_BEARER_TOKEN env var)",
    )
    parser.add_argument(
        "--session-id",
        default="00000000-0000-4000-8000-000000000001",
        help="Target EditSession UUID",
    )
    parser.add_argument(
        "--fault-inject-url",
        default=None,
        help="Optional staging fault-injection endpoint for primary provider failover",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional file path to write JSON summary artifact",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and emit synthetic PASS summary without live HTTP",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Scenario C."""
    args = parse_args(argv)
    tier_cfg = load_tier_config(args.tier)

    if args.dry_run:
        result = asyncio.run(run_dry_run(args.tier, tier_cfg))
    else:
        result = asyncio.run(
            run_live(
                tier=args.tier,
                tier_cfg=tier_cfg,
                base_url=args.base_url.rstrip("/"),
                metrics_url=args.metrics_url,
                jwt_token=args.jwt_token,
                metrics_token=args.metrics_token,
                session_id=args.session_id,
                fault_inject_url=args.fault_inject_url,
            )
        )

    rendered = json.dumps(result, indent=2)
    print(rendered)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
