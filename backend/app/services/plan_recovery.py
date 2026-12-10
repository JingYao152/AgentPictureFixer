"""Periodic watchdog and reconciliation for async runs and active plans."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any
import uuid

from arq.jobs import Job, JobStatus
from sqlalchemy import func, select, update

from app.core.config import TOOL_DEADLINE_SECONDS, settings, tool_deadline_seconds
from app.core.errors import ErrorCode
from app.models.batch_job import BatchJob, BatchJobItem
from app.models.plan import ExecutionPlan
from app.models.tool_run import ToolRun
from app.services.batch_svc import QUEUE_BATCH_ITEM, publish_batch_event
from app.services.plan_svc import PlanService, resume_session_plans
from app.services.queue_svc import QueueService, get_arq_pool
from app.worker.worker import publish_session_event

if TYPE_CHECKING:
    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)
_ACTIVE = {"running", "queued"}
_TERMINAL_RUNS = {"succeeded", "failed", "cancelled"}
LEASE_EXPIRY_GRACE_SECONDS = 35
RECOVERY_BATCH_LIMIT = 200
RECOVER_LOCK_KEY = "lock:recover_plans"
RECOVER_LOCK_TTL_SECONDS = 55


def _expire_run(run: ToolRun, message: str) -> None:
    """Apply timeout failure fields to a run.

    Args:
        run: Run to expire.
        message: User-facing expiry message.
    """
    run.status = "failed"
    run.error_message = message
    run.error_code = ErrorCode.JOB_TIMEOUT
    run.error_params = {
        "task": run.tool_name,
        "deadline_seconds": tool_deadline_seconds(run.tool_name),
    }
    run.finished_at = datetime.now(UTC)


async def _load_locked_plan_run(
    db: AsyncSession, plan_id: uuid.UUID, run_id: uuid.UUID
) -> tuple[ExecutionPlan, ToolRun] | None:
    """Lock an active plan and its still-unsettled step run.

    Args:
        db: Database session.
        plan_id: Parent plan UUID.
        run_id: Step run UUID.

    Returns:
        The locked plan and run, or None when either is missing or settled.
    """
    result = await db.execute(
        select(ExecutionPlan)
        .where(ExecutionPlan.id == plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    plan = result.scalar_one_or_none()
    if plan is None or plan.status not in _ACTIVE:
        return None
    if not any(
        step.get("run_id") == str(run_id)
        and step.get("status") in {"queued", "running"}
        for step in plan.dag_steps or []
    ):
        return None
    run = await db.get(
        ToolRun,
        run_id,
        with_for_update=True,
        populate_existing=True,
    )
    if run is None or run.plan_id != plan_id:
        return None
    return plan, run


async def _publish_expiry(redis_client: aioredis.Redis | None, run: ToolRun) -> None:
    """Broadcast a run that the watchdog expired.

    Args:
        redis_client: Worker Redis client, when available.
        run: Run marked failed by the watchdog.
    """
    if redis_client is None:
        return
    await publish_session_event(
        redis_client,
        str(run.session_id),
        {
            "event_type": "error",
            "session_id": str(run.session_id),
            "tool_run_id": str(run.id),
            "tool_name": run.tool_name,
            "progress": run.progress,
            "status": "failed",
            "error": run.error_message,
            "error_code": run.error_code,
            "params": run.error_params or {},
        },
    )


async def _lease_is_missing(
    redis_client: aioredis.Redis | None,
    lease_key: str,
) -> bool:
    """Return True only when Redis is reachable and confirms the lease key is absent.

    Args:
        redis_client: Optional async Redis client.
        lease_key: Heartbeat lease key to inspect.

    Returns:
        True if Redis confirms `EXISTS == 0`, False when lease exists or Redis fails.
    """
    if redis_client is None:
        return False
    try:
        exists_val = await redis_client.exists(lease_key)
    except Exception:
        logger.warning(
            "Redis lease check failed for %s; falling back to hard deadline",
            lease_key,
            exc_info=True,
        )
        return False
    return exists_val == 0


async def expire_stale_runs(
    factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis | None = None,
    *,
    lease_redis: aioredis.Redis | None = None,
) -> int:
    """Fail queued/running runs past their deadline or missing a 30s heartbeat lease.

    The status change is a compare-and-set update, so concurrent scanners from
    multiple worker replicas cannot fail the same run twice.

    Args:
        factory: Worker database session factory.
        redis_client: Worker Redis client used for Pub/Sub failure events (and
            lease checks when ``lease_redis`` is omitted).
        lease_redis: Optional cache Redis client preferred for lease checks.

    Returns:
        Number of runs expired in this pass.
    """
    effective_lease_redis = lease_redis or redis_client
    now = datetime.now(UTC)
    shortest_window = min(
        LEASE_EXPIRY_GRACE_SECONDS, min(TOOL_DEADLINE_SECONDS.values())
    )
    lookback = timedelta(seconds=shortest_window)
    async with factory() as db:
        result = await db.execute(
            select(ToolRun)
            .where(
                ToolRun.status.in_(_ACTIVE),
                func.coalesce(ToolRun.started_at, ToolRun.created_at) <= now - lookback,
            )
            .order_by(ToolRun.created_at.asc())
            .limit(RECOVERY_BATCH_LIMIT)
        )
        candidates = list(result.scalars().all())

    expired_count = 0
    for run in candidates:
        deadline = tool_deadline_seconds(run.tool_name)
        anchor = run.started_at or run.created_at
        if anchor is None:
            continue
        past_hard_deadline = anchor <= now - timedelta(seconds=deadline)
        lease_missing = False
        if (
            not past_hard_deadline
            and run.status == "running"
            and anchor <= now - timedelta(seconds=LEASE_EXPIRY_GRACE_SECONDS)
        ):
            lease_missing = await _lease_is_missing(
                effective_lease_redis, f"run:lease:{run.id}"
            )
        if not past_hard_deadline and not lease_missing:
            continue
        original_status = run.status
        message = (
            "Task execution expired; please retry"
            if original_status == "running"
            else "Task expired before execution; please retry"
        )
        error_params = {
            "task": run.tool_name,
            "deadline_seconds": deadline,
        }
        finished_at = datetime.now(UTC)
        async with factory() as db:
            updated = await db.execute(
                update(ToolRun)
                .where(ToolRun.id == run.id, ToolRun.status == original_status)
                .values(
                    status="failed",
                    error_message=message,
                    error_code=ErrorCode.JOB_TIMEOUT,
                    error_params=error_params,
                    finished_at=finished_at,
                )
                .returning(ToolRun)
            )
            expired_run = updated.scalar_one_or_none()
            await db.commit()
        if expired_run is None:
            continue
        expired_count += 1
        try:
            await _publish_expiry(redis_client, expired_run)
        except Exception:
            logger.exception("Failed to publish expiry for run %s", expired_run.id)
        if expired_run.plan_id is not None:
            try:
                async with factory() as db:
                    fresh = await db.get(
                        ToolRun,
                        expired_run.id,
                        populate_existing=True,
                    )
                    if isinstance(fresh, ToolRun):
                        await PlanService.advance_after_tool_run(db, fresh)
            except Exception:
                logger.exception(
                    "Failed to advance plan for expired run %s", expired_run.id
                )
        try:
            async with factory() as db:
                await resume_session_plans(db, expired_run.session_id)
        except Exception:
            logger.exception(
                "Failed to resume plans for session of expired run %s", expired_run.id
            )
    return expired_count


async def _reconcile_plan_run(
    factory: async_sessionmaker[AsyncSession], plan_id: uuid.UUID, raw_id: object
) -> None:
    """Re-enqueue or fail one plan-bound run that has not settled.

    Args:
        factory: Worker database session factory.
        plan_id: Parent plan UUID.
        raw_id: Step run id as stored in the plan JSON.
    """
    run_id = uuid.UUID(str(raw_id))
    async with factory() as db:
        loaded = await _load_locked_plan_run(db, plan_id, run_id)
        if loaded is None:
            return
        _plan, run = loaded
        if run.status in _TERMINAL_RUNS:
            await PlanService.advance_after_tool_run(db, run)
            return
        if run.status != "queued":
            return
        runtime_meta = (run.result_data or {}).get("_runtime")
        continuation_job_id: str | None = None
        if isinstance(runtime_meta, dict):
            upstream_async = runtime_meta.get("upstream_async")
            if isinstance(upstream_async, dict) and upstream_async.get("poll_count"):
                continuation_job_id = (
                    f"{run_id}:poll:{int(upstream_async['poll_count'])}"
                )
            elif runtime_meta.get("defer_count"):
                continuation_job_id = (
                    f"{run_id}:defer:{int(runtime_meta['defer_count'])}"
                )
        job_args = (run.session_id, run.id, run.tool_name, run.input_params)
        await db.commit()

    pool = await get_arq_pool()
    if continuation_job_id is not None:
        cont_status = await Job(continuation_job_id, pool).status()
        if cont_status in {
            JobStatus.deferred,
            JobStatus.queued,
            JobStatus.in_progress,
        }:
            return
    else:
        await QueueService.enqueue_tool_job(*job_args)
        if await Job(str(run_id), pool).status() != JobStatus.complete:
            return

    async with factory() as db:
        loaded = await _load_locked_plan_run(db, plan_id, run_id)
        if loaded is None:
            return
        _plan, run = loaded
        if run.status != "queued":
            return
        _expire_run(run, "Task expired before execution; please retry")
        await db.commit()
        await PlanService.advance_after_tool_run(db, run)


async def _reconcile_plan(
    factory: async_sessionmaker[AsyncSession], plan_id: uuid.UUID
) -> None:
    """Reconcile one active plan and advance it when it is runnable.

    Args:
        factory: Worker database session factory.
        plan_id: Active plan UUID.
    """
    try:
        async with factory() as db:
            plan = await db.get(ExecutionPlan, plan_id)
            if plan is None or plan.status not in _ACTIVE:
                return
            run_ids = [
                step.get("run_id")
                for step in plan.dag_steps or []
                if step.get("status") in {"queued", "running"} and step.get("run_id")
            ]

        for raw_id in run_ids:
            try:
                await _reconcile_plan_run(factory, plan_id, raw_id)
            except Exception:
                logger.exception("Failed to reconcile plan %s run %s", plan_id, raw_id)

        async with factory() as db:
            result = await db.execute(
                select(ExecutionPlan)
                .where(ExecutionPlan.id == plan_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            plan = result.scalar_one_or_none()
            if plan is not None and plan.status == "running":
                await PlanService.advance_plan(plan, db)
    except Exception:
        logger.exception("Failed to reconcile plan %s", plan_id)


async def expire_stale_batches(
    factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis | None = None,
    *,
    lease_redis: aioredis.Redis | None = None,
) -> int:
    """Expire orphaned running BatchJobItems and settle completed/stalled BatchJobs.

    Args:
        factory: Worker database session factory.
        redis_client: Optional Redis client for SSE Pub/Sub updates (and lease
            verification when ``lease_redis`` is omitted).
        lease_redis: Optional cache Redis client preferred for lease checks.

    Returns:
        Number of orphaned batch items expired in this pass.
    """
    effective_lease_redis = lease_redis or redis_client
    now = datetime.now(UTC)
    grace_cutoff = now - timedelta(seconds=LEASE_EXPIRY_GRACE_SECONDS)
    hard_cutoff = now - timedelta(seconds=settings.worker_job_timeout_seconds)

    async with factory() as db:
        item_result = await db.execute(
            select(BatchJobItem)
            .where(
                BatchJobItem.status == "running",
                BatchJobItem.started_at.is_not(None),
                BatchJobItem.started_at <= grace_cutoff,
            )
            .order_by(BatchJobItem.started_at.asc())
            .limit(RECOVERY_BATCH_LIMIT)
        )
        candidate_items = list(item_result.scalars().all())

    expired_items = 0
    for item in candidate_items:
        started = item.started_at
        if started is None:
            continue
        past_hard = started <= hard_cutoff
        lease_missing = (
            False
            if past_hard
            else await _lease_is_missing(
                effective_lease_redis, f"batch:lease:{item.batch_job_id}:{item.id}"
            )
        )
        if not past_hard and not lease_missing:
            continue

        settled_status: str | None = None
        total_items = 0
        completed_items = 0
        failed_items = 0
        cancelled_parent = False
        async with factory() as db:
            parent_status_res = await db.execute(
                select(BatchJob.status).where(BatchJob.id == item.batch_job_id)
            )
            parent_status = parent_status_res.scalar_one_or_none()
            if parent_status == "cancelled":
                cancelled_parent = True
                upd_cancel = await db.execute(
                    update(BatchJobItem)
                    .where(BatchJobItem.id == item.id, BatchJobItem.status == "running")
                    .values(status="cancelled", finished_at=now)
                    .returning(BatchJobItem.id)
                )
                await db.commit()
                if upd_cancel.scalar_one_or_none() is not None:
                    expired_items += 1
                continue

            upd_item = await db.execute(
                update(BatchJobItem)
                .where(BatchJobItem.id == item.id, BatchJobItem.status == "running")
                .values(
                    status="failed",
                    error_code=str(ErrorCode.JOB_TIMEOUT),
                    error_message="Batch item execution expired; please retry",
                    finished_at=now,
                )
                .returning(BatchJobItem.id)
            )
            if upd_item.scalar_one_or_none() is None:
                await db.commit()
                continue

            counter_res = await db.execute(
                update(BatchJob)
                .where(BatchJob.id == item.batch_job_id)
                .values(failed_items=BatchJob.failed_items + 1, updated_at=now)
                .returning(
                    BatchJob.total_items,
                    BatchJob.completed_items,
                    BatchJob.failed_items,
                    BatchJob.status,
                )
            )
            row = counter_res.one_or_none()
            if row is not None:
                total_items, completed_items, failed_items, current_status = (
                    int(row[0]),
                    int(row[1]),
                    int(row[2]),
                    str(row[3]),
                )
                if (
                    current_status == "running"
                    and completed_items + failed_items >= total_items
                ):
                    final_status = (
                        "completed"
                        if failed_items == 0
                        else ("partial_failed" if completed_items > 0 else "failed")
                    )
                    cas = await db.execute(
                        update(BatchJob)
                        .where(
                            BatchJob.id == item.batch_job_id,
                            BatchJob.status == "running",
                        )
                        .values(status=final_status, finished_at=now, updated_at=now)
                        .returning(BatchJob.id)
                    )
                    if cas.scalar_one_or_none() is not None:
                        settled_status = final_status
            await db.commit()

        if cancelled_parent:
            continue

        expired_items += 1
        if redis_client is not None:
            try:
                await publish_batch_event(
                    redis_client,
                    item.batch_job_id,
                    {
                        "event_type": "item_failed",
                        "batch_id": str(item.batch_job_id),
                        "item_id": str(item.id),
                        "item_index": item.item_index,
                        "status": "failed",
                        "progress": item.progress,
                        "error_code": str(ErrorCode.JOB_TIMEOUT),
                        "error_message": "Batch item execution expired; please retry",
                        "completed_items": completed_items,
                        "failed_items": failed_items,
                    },
                )
                if settled_status is not None:
                    await publish_batch_event(
                        redis_client,
                        item.batch_job_id,
                        {
                            "event_type": "batch_completed",
                            "batch_id": str(item.batch_job_id),
                            "status": settled_status,
                            "total_items": total_items,
                            "completed_items": completed_items,
                            "failed_items": failed_items,
                        },
                    )
            except Exception:
                logger.exception(
                    "Failed to publish batch expiry event for %s", item.batch_job_id
                )

    # Settle any running BatchJob whose counters already reached total_items.
    async with factory() as db:
        job_result = await db.execute(
            select(BatchJob)
            .where(BatchJob.status == "running")
            .order_by(BatchJob.created_at.asc())
            .limit(RECOVERY_BATCH_LIMIT)
        )
        running_jobs = list(job_result.scalars().all())

    for batch_job in running_jobs:
        if batch_job.completed_items + batch_job.failed_items < batch_job.total_items:
            anchor = batch_job.updated_at or batch_job.created_at
            if anchor is None:
                continue
            past_hard = anchor <= hard_cutoff
            past_grace = anchor <= grace_cutoff
            if not past_hard and not past_grace:
                continue
            parent_lease_key = f"batch:lease:{batch_job.id}"
            lease_missing = (
                False
                if past_hard
                else await _lease_is_missing(effective_lease_redis, parent_lease_key)
            )
            if not past_hard and not lease_missing:
                continue

            async with factory() as db:
                running_sub_res = await db.execute(
                    select(BatchJobItem.id)
                    .where(
                        BatchJobItem.batch_job_id == batch_job.id,
                        BatchJobItem.status == "running",
                    )
                    .limit(1)
                )
                if running_sub_res.scalar_one_or_none() is not None:
                    continue
                queued_sub_res = await db.execute(
                    select(BatchJobItem)
                    .where(
                        BatchJobItem.batch_job_id == batch_job.id,
                        BatchJobItem.status == "queued",
                    )
                    .order_by(BatchJobItem.item_index.asc())
                )
                queued_items = list(queued_sub_res.scalars().all())

            if queued_items:
                if not past_hard:
                    requeued = 0
                    try:
                        pool = await get_arq_pool()
                        for q_item in queued_items:
                            base_job_id = f"batch_item:{q_item.id}"
                            job_status = await Job(base_job_id, pool).status()
                            if job_status in {
                                JobStatus.queued,
                                JobStatus.in_progress,
                                JobStatus.deferred,
                            }:
                                continue
                            retry_job_id = (
                                base_job_id
                                if job_status == JobStatus.not_found
                                else f"{base_job_id}:recover:{int(now.timestamp())}"
                            )
                            await pool.enqueue_job(
                                "execute_batch_item_job",
                                str(batch_job.id),
                                str(q_item.id),
                                _job_id=retry_job_id,
                                _queue_name=QUEUE_BATCH_ITEM,
                            )
                            requeued += 1
                    except Exception:
                        logger.exception(
                            "Failed to requeue stalled batch %s items", batch_job.id
                        )
                    if requeued > 0 and effective_lease_redis is not None:
                        try:
                            await effective_lease_redis.set(
                                parent_lease_key,
                                "1",
                                ex=LEASE_EXPIRY_GRACE_SECONDS,
                            )
                        except Exception:
                            logger.warning(
                                "Failed to set grace lease for requeued batch %s",
                                batch_job.id,
                                exc_info=True,
                            )
                    continue

                # Hard timeout: CAS-fail stranded queued items and settle parent.
                failed_entries: list[BatchJobItem] = []
                settled_status: str | None = None
                total_items = batch_job.total_items
                completed_items = batch_job.completed_items
                failed_items = batch_job.failed_items
                stale_msg = "Batch item queued too long without execution; please retry"
                async with factory() as db:
                    for q_item in queued_items:
                        upd_q = await db.execute(
                            update(BatchJobItem)
                            .where(
                                BatchJobItem.id == q_item.id,
                                BatchJobItem.status == "queued",
                            )
                            .values(
                                status="failed",
                                error_code=str(ErrorCode.JOB_TIMEOUT),
                                error_message=stale_msg,
                                finished_at=now,
                            )
                            .returning(BatchJobItem.id)
                        )
                        if upd_q.scalar_one_or_none() is not None:
                            failed_entries.append(q_item)

                    if failed_entries:
                        counter_res = await db.execute(
                            update(BatchJob)
                            .where(BatchJob.id == batch_job.id)
                            .values(
                                failed_items=BatchJob.failed_items
                                + len(failed_entries),
                                updated_at=now,
                            )
                            .returning(
                                BatchJob.total_items,
                                BatchJob.completed_items,
                                BatchJob.failed_items,
                                BatchJob.status,
                            )
                        )
                        row = counter_res.one_or_none()
                        if row is not None:
                            (
                                total_items,
                                completed_items,
                                failed_items,
                                current_status,
                            ) = (
                                int(row[0]),
                                int(row[1]),
                                int(row[2]),
                                str(row[3]),
                            )
                            if (
                                current_status == "running"
                                and completed_items + failed_items >= total_items
                            ):
                                final_status = (
                                    "completed"
                                    if failed_items == 0
                                    else (
                                        "partial_failed"
                                        if completed_items > 0
                                        else "failed"
                                    )
                                )
                                cas = await db.execute(
                                    update(BatchJob)
                                    .where(
                                        BatchJob.id == batch_job.id,
                                        BatchJob.status == "running",
                                    )
                                    .values(
                                        status=final_status,
                                        finished_at=now,
                                        updated_at=now,
                                    )
                                    .returning(BatchJob.id)
                                )
                                if cas.scalar_one_or_none() is not None:
                                    settled_status = final_status
                    await db.commit()

                expired_items += len(failed_entries)
                if redis_client is not None and failed_entries:
                    try:
                        for q_item in failed_entries:
                            await publish_batch_event(
                                redis_client,
                                batch_job.id,
                                {
                                    "event_type": "item_failed",
                                    "batch_id": str(batch_job.id),
                                    "item_id": str(q_item.id),
                                    "item_index": q_item.item_index,
                                    "status": "failed",
                                    "progress": q_item.progress,
                                    "error_code": str(ErrorCode.JOB_TIMEOUT),
                                    "error_message": stale_msg,
                                    "completed_items": completed_items,
                                    "failed_items": failed_items,
                                },
                            )
                        if settled_status is not None:
                            await publish_batch_event(
                                redis_client,
                                batch_job.id,
                                {
                                    "event_type": "batch_completed",
                                    "batch_id": str(batch_job.id),
                                    "status": settled_status,
                                    "total_items": total_items,
                                    "completed_items": completed_items,
                                    "failed_items": failed_items,
                                },
                            )
                    except Exception:
                        logger.exception(
                            "Failed to publish stalled batch expiry event for %s",
                            batch_job.id,
                        )
                continue

        final_status = (
            "completed"
            if batch_job.failed_items == 0
            else ("partial_failed" if batch_job.completed_items > 0 else "failed")
        )
        async with factory() as db:
            cas = await db.execute(
                update(BatchJob)
                .where(BatchJob.id == batch_job.id, BatchJob.status == "running")
                .values(status=final_status, finished_at=now, updated_at=now)
                .returning(BatchJob.id)
            )
            won = cas.scalar_one_or_none() is not None
            await db.commit()
        if won and redis_client is not None:
            try:
                await publish_batch_event(
                    redis_client,
                    batch_job.id,
                    {
                        "event_type": "batch_completed",
                        "batch_id": str(batch_job.id),
                        "status": final_status,
                        "total_items": batch_job.total_items,
                        "completed_items": batch_job.completed_items,
                        "failed_items": batch_job.failed_items,
                    },
                )
            except Exception:
                logger.exception(
                    "Failed to publish batch completion event for %s", batch_job.id
                )

    return expired_items


async def recover_plans(ctx: dict[Any, Any]) -> None:
    """Expire stale runs/batches and reconcile active plans under a leader lock.

    Args:
        ctx: ARQ context containing ``db_session_factory`` and optional ``redis``.
    """
    factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    pubsub_redis: aioredis.Redis | None = ctx.get("redis")
    lease_redis: aioredis.Redis | None = ctx.get("cache_redis") or pubsub_redis

    if lease_redis is not None:
        try:
            acquired = await lease_redis.set(
                RECOVER_LOCK_KEY,
                str(uuid.uuid4()),
                nx=True,
                ex=RECOVER_LOCK_TTL_SECONDS,
            )
        except Exception:
            logger.warning(
                "Failed to acquire %s leader lock; skipping tick",
                RECOVER_LOCK_KEY,
                exc_info=True,
            )
            return
        if not acquired:
            return

    await expire_stale_runs(factory, pubsub_redis, lease_redis=lease_redis)
    try:
        await expire_stale_batches(factory, pubsub_redis, lease_redis=lease_redis)
    except Exception:
        logger.exception("Failed to expire stale batches during recovery")

    async with factory() as db:
        result = await db.execute(
            select(ExecutionPlan.id)
            .where(ExecutionPlan.status.in_(_ACTIVE))
            .order_by(ExecutionPlan.created_at.asc())
            .limit(RECOVERY_BATCH_LIMIT)
        )
        plan_ids = list(result.scalars().all())

    for plan_id in plan_ids:
        await _reconcile_plan(factory, plan_id)
