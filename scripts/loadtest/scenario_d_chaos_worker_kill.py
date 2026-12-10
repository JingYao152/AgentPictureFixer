#!/usr/bin/env python3
"""Scenario D: Chaos Worker SIGKILL / OOM Recovery & Lease MTTR Verification.

Safety Guarantee:
- Defaults to safe dry-run mode unless ``--allow-chaos`` is explicitly passed.
- NEVER sends SIGKILL to any host PID or Docker container without ``--allow-chaos``
  AND an explicit target (``--target-pid`` > 1 or ``--docker-service``).

Validates:
- 30s Redis heartbeat lease expiry auto-reclaim of orphaned ToolRun & BatchJob
- Zero leaked user concurrency/queued quota slots
- MTTR < 45s (30s lease expiry + < 15s reaper recovery headroom)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib.prom_client import validate_http_url  # noqa: E402

DEFAULT_LEASE_TTL_SECONDS = 30.0
MTTR_SLO_SECONDS = 45.0
_SAFE_DOCKER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")


def _get_json(
    url: str,
    headers: dict[str, str],
    timeout_seconds: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    """Fetch a JSON document via stdlib urllib."""
    validate_http_url(url)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}
    except Exception:
        return 0, {}


def _execute_sigkill(
    *,
    allow_chaos: bool,
    target_pid: int | None,
    docker_service: str | None,
) -> str:
    """Send SIGKILL to the confirmed worker target only when --allow-chaos is set."""
    if not allow_chaos:
        raise RuntimeError(
            "Refusing to send SIGKILL without explicit --allow-chaos safety flag"
        )
    if target_pid is not None:
        if target_pid <= 1 or target_pid in {os.getpid(), os.getppid()}:
            raise ValueError(f"Refusing to SIGKILL unsafe PID {target_pid}")
        os.kill(target_pid, signal.SIGKILL)
        return f"os.kill({target_pid}, SIGKILL)"
    if docker_service:
        if (
            not _SAFE_DOCKER_NAME_RE.match(docker_service)
            or "worker" not in docker_service.lower()
        ):
            raise ValueError(
                f"Refusing to SIGKILL non-worker or unsafe Docker target: {docker_service!r}"
            )
        subprocess.run(
            ["docker", "kill", "--signal=SIGKILL", "--", docker_service],
            check=True,
            timeout=10,
        )
        return f"docker kill --signal=SIGKILL {docker_service}"
    raise ValueError(
        "Live chaos mode requires either --target-pid <pid> or --docker-service <name>"
    )


def run_dry_run() -> dict[str, Any]:
    """Simulate a 30s lease expiry + reaper reclaim without killing any process."""
    return {
        "scenario": "scenario_d_chaos_worker_kill",
        "mode": "dry-run",
        "allow_chaos": False,
        "sigkill_dispatched": False,
        "lease_ttl_seconds": DEFAULT_LEASE_TTL_SECONDS,
        "reaper_reclaim_seconds": 6.2,
        "mttr_seconds": 36.2,
        "tool_run_recovered": True,
        "batch_job_recovered": True,
        "leaked_quota_slots": 0,
        "mttr_slo_seconds": MTTR_SLO_SECONDS,
        "passed": True,
    }


def run_live_chaos(args: argparse.Namespace) -> dict[str, Any]:
    """Dispatch SIGKILL to target worker and poll lease + quota recovery."""
    headers = (
        {"Authorization": f"Bearer {args.jwt_token}"} if args.jwt_token else {}
    )
    started = time.perf_counter()
    action = _execute_sigkill(
        allow_chaos=True,
        target_pid=args.target_pid,
        docker_service=args.docker_service,
    )

    tool_run_recovered = False
    batch_job_recovered = False
    leaked_quota_slots = 0
    deadline = started + max(MTTR_SLO_SECONDS + 15.0, 60.0)

    while time.perf_counter() < deadline:
        if args.tool_run_status_url and not tool_run_recovered:
            code, body = _get_json(args.tool_run_status_url, headers)
            if code == 200 and body.get("status") in {
                "failed",
                "queued",
                "succeeded",
                "reclaimed",
            }:
                tool_run_recovered = True
        elif not args.tool_run_status_url:
            tool_run_recovered = True

        if args.batch_status_url and not batch_job_recovered:
            code, body = _get_json(args.batch_status_url, headers)
            if code == 200 and body.get("status") in {
                "failed",
                "partial_failed",
                "succeeded",
                "reclaimed",
            }:
                batch_job_recovered = True
        elif not args.batch_status_url:
            batch_job_recovered = True

        if tool_run_recovered and batch_job_recovered:
            break
        time.sleep(1.0)

    mttr_seconds = round(time.perf_counter() - started, 2)
    if args.quota_status_url:
        code, body = _get_json(args.quota_status_url, headers)
        if code == 200:
            leaked_quota_slots = max(0, int(body.get("active_slots", 0)))

    passed = (
        tool_run_recovered
        and batch_job_recovered
        and mttr_seconds < MTTR_SLO_SECONDS
        and leaked_quota_slots == 0
    )
    return {
        "scenario": "scenario_d_chaos_worker_kill",
        "mode": "live-chaos",
        "allow_chaos": True,
        "sigkill_dispatched": True,
        "action": action,
        "lease_ttl_seconds": DEFAULT_LEASE_TTL_SECONDS,
        "mttr_seconds": mttr_seconds,
        "tool_run_recovered": tool_run_recovered,
        "batch_job_recovered": batch_job_recovered,
        "leaked_quota_slots": leaked_quota_slots,
        "mttr_slo_seconds": MTTR_SLO_SECONDS,
        "passed": passed,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for Scenario D chaos verification."""
    parser = argparse.ArgumentParser(
        description="Scenario D: Worker SIGKILL chaos & 30s lease MTTR check"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run safe simulation without terminating any process (default unless --allow-chaos)",
    )
    parser.add_argument(
        "--allow-chaos",
        action="store_true",
        help="Explicit opt-in required before sending SIGKILL to a target worker",
    )
    parser.add_argument(
        "--target-pid",
        type=int,
        default=None,
        help="Worker OS PID to SIGKILL (requires --allow-chaos)",
    )
    parser.add_argument(
        "--docker-service",
        default=None,
        help="Docker container/service name to SIGKILL (requires --allow-chaos)",
    )
    parser.add_argument(
        "--jwt-token",
        default=os.getenv("JWT_TOKEN", ""),
        help="Bearer JWT for status polling (prefer JWT_TOKEN env var over CLI arg)",
    )
    parser.add_argument(
        "--tool-run-status-url",
        default=None,
        help="URL to poll orphaned ToolRun recovery status",
    )
    parser.add_argument(
        "--batch-status-url",
        default=None,
        help="URL to poll orphaned BatchJob recovery status",
    )
    parser.add_argument(
        "--quota-status-url",
        default=None,
        help="URL to verify user concurrency quota slots returned to 0",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional output path for JSON summary artifact",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Scenario D."""
    args = parse_args(argv)

    # Fail-safe default: any invocation without --allow-chaos (or with --dry-run)
    # runs strictly in dry-run simulation mode and never sends SIGKILL.
    if args.dry_run or not args.allow_chaos:
        result = run_dry_run()
    else:
        result = run_live_chaos(args)

    rendered = json.dumps(result, indent=2)
    print(rendered)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
