"""Per-user queued-run quota enforcement."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from app.core.config import settings
from app.models.session import EditSession
from app.models.tool_run import ToolRun

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession


_ACTIVE_RUN_STATUSES = ("queued", "running")
_SESSION_LOCK_NAMESPACE = b"session_slot:"
_USER_QUEUE_LOCK_NAMESPACE = b"user_queue:"
_BATCH_QUEUE_LOCK_NAMESPACE = b"batch_queue:"


class QueueFullError(RuntimeError):
    """Raised when a user already has the maximum number of queued runs."""

    def __init__(self, limit: int) -> None:
        """Initialize the quota error.

        Args:
            limit: Configured maximum queued run count.
        """
        super().__init__(f"Queue is full (limit {limit})")
        self.limit = limit


class SessionBusyError(RuntimeError):
    """Raised when a session already has a queued or running asynchronous run."""

    def __init__(self, active_run_id: uuid.UUID, tool_name: str) -> None:
        """Initialize the admission error.

        Args:
            active_run_id: Run currently holding the session's execution slot.
            tool_name: Tool of that run.
        """
        super().__init__(f"Session already has an active {tool_name} run")
        self.active_run_id = active_run_id
        self.tool_name = tool_name


def _advisory_lock_int64(namespace: bytes, entity_id: uuid.UUID) -> int:
    """Derive a domain-separated signed 64-bit advisory-lock key via blake2b.

    Args:
        namespace: Domain separation prefix bytes.
        entity_id: Entity UUID being guarded.

    Returns:
        Signed 64-bit integer accepted by single-argument `pg_advisory_xact_lock`.
    """
    digest = hashlib.blake2b(namespace + entity_id.bytes, digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def _session_lock_key(session_id: uuid.UUID) -> int:
    """Derive a stable signed 64-bit advisory-lock key from a session id.

    Args:
        session_id: Session whose execution slot is being guarded.

    Returns:
        Signed 64-bit integer accepted by `pg_advisory_xact_lock`.
    """
    return _advisory_lock_int64(_SESSION_LOCK_NAMESPACE, session_id)


async def ensure_session_execution_slot(
    db: AsyncSession, session_id: uuid.UUID
) -> None:
    """Reserve the session's single execution slot inside the caller's transaction.

    Serializes count-and-insert for one session so concurrent submissions
    cannot both observe an empty slot.

    Args:
        db: Session whose transaction will insert the run.
        session_id: Session that must hold no queued or running run.

    Raises:
        SessionBusyError: The session already has an active asynchronous run.
    """
    await db.execute(select(func.pg_advisory_xact_lock(_session_lock_key(session_id))))
    result = await db.execute(
        select(ToolRun.id, ToolRun.tool_name)
        .where(
            ToolRun.session_id == session_id,
            ToolRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
        .order_by(ToolRun.created_at.asc())
        .limit(1)
    )
    active = result.first()
    if active is not None:
        raise SessionBusyError(active[0], active[1])


def _advisory_key(user_id: uuid.UUID) -> int:
    """Derive a stable signed 64-bit advisory-lock key from a user id.

    Args:
        user_id: User whose queue is being guarded.

    Returns:
        Signed 64-bit integer accepted by `pg_advisory_xact_lock`.
    """
    return _advisory_lock_int64(_USER_QUEUE_LOCK_NAMESPACE, user_id)


def _batch_lock_key(user_id: uuid.UUID) -> int:
    """Derive a stable signed 64-bit advisory-lock key for batch job quotas.

    Args:
        user_id: User whose batch job queue is being guarded.

    Returns:
        Signed 64-bit integer accepted by `pg_advisory_xact_lock`.
    """
    return _advisory_lock_int64(_BATCH_QUEUE_LOCK_NAMESPACE, user_id)


async def ensure_queue_slot(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Reserve a queue slot inside the caller's transaction.

    The advisory transaction lock serializes count-and-insert for one user, so
    concurrent submissions cannot overshoot the limit.

    Args:
        db: Session whose transaction will insert the run.
        user_id: Owner whose queued runs are counted.

    Raises:
        QueueFullError: The user already has the configured number of queued runs.
    """
    await db.execute(select(func.pg_advisory_xact_lock(_advisory_key(user_id))))
    queued = await db.scalar(
        select(func.count(ToolRun.id))
        .join(EditSession, ToolRun.session_id == EditSession.id)
        .where(EditSession.user_id == user_id, ToolRun.status == "queued")
    )
    limit = settings.user_max_queued_runs
    if (queued or 0) >= limit:
        raise QueueFullError(limit)


async def ensure_batch_queue_slot(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Reserve a batch-job queue slot inside the caller's transaction.

    Uses a dedicated domain-separated 64-bit advisory lock namespace so it does
    not collide with single-run or per-session advisory locks, and enforces the
    user's active (`queued` + `running`) batch job cap.

    Args:
        db: Session whose transaction will insert the batch job.
        user_id: Owner whose active batch jobs are counted.

    Raises:
        QueueFullError: The user already has the maximum number of active batch jobs.
    """
    from app.models.batch_job import BatchJob

    await db.execute(select(func.pg_advisory_xact_lock(_batch_lock_key(user_id))))
    active = await db.scalar(
        select(func.count(BatchJob.id)).where(
            BatchJob.user_id == user_id,
            BatchJob.status.in_(_ACTIVE_RUN_STATUSES),
        )
    )
    limit = settings.user_max_queued_runs
    if (active or 0) >= limit:
        raise QueueFullError(limit)
