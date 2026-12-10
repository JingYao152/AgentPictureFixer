"""Tool-run lifecycle helpers shared by the API, plans, and the watchdog."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core.errors import ErrorCode
from app.services.queue_svc import QueueService

if TYPE_CHECKING:
    import redis.asyncio as aioredis

    from app.models.tool_run import ToolRun

TERMINAL_RUN_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


def mark_run_cancelled(run: ToolRun) -> bool:
    """Transition a non-terminal run into the cancelled terminal state.

    Args:
        run: Run to mutate in the caller's transaction.

    Returns:
        True when the run changed state, False when it was already terminal.
    """
    if run.status in TERMINAL_RUN_STATUSES:
        return False
    run.status = "cancelled"
    run.error_code = ErrorCode.JOB_CANCELLED
    run.error_params = {}
    run.error_message = "Task cancelled"
    run.finished_at = datetime.now(UTC)
    return True


def cancelled_event(run: ToolRun) -> dict[str, Any]:
    """Build the SSE payload announcing a cancelled run.

    Args:
        run: Cancelled run.

    Returns:
        Event payload carrying the stable cancellation code.
    """
    return {
        "event_type": "cancelled",
        "session_id": str(run.session_id),
        "tool_run_id": str(run.id),
        "tool_name": run.tool_name,
        "progress": run.progress,
        "status": "cancelled",
        "error": run.error_message,
        "error_code": run.error_code,
        "params": run.error_params or {},
    }


async def publish_run_cancelled(redis_client: aioredis.Redis, run: ToolRun) -> None:
    """Broadcast a cancelled run and best-effort abort its queued ARQ job.

    Args:
        redis_client: Active async Redis client.
        run: Run that was cancelled.
    """
    await QueueService.abort_tool_job(run.id)
    from app.worker.worker import publish_session_event

    await publish_session_event(redis_client, str(run.session_id), cancelled_event(run))
