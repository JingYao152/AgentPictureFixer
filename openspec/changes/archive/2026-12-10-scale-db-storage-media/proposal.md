## Why

Under high concurrency (thousands of active editors, frequent canvas saves, concurrent AI tool submissions, and multi-layer PSD/image exports), the current persistence, object storage, and media processing foundation hits five compounding bottlenecks identified in source audit:

1. **Database pool & PgBouncer incompatibility**: `backend/app/core/database.py` creates a single static `asyncpg` engine with no `pool_recycle`, no `statement_cache_size=0` option for PgBouncer Transaction Pooling, no `command_timeout` / `statement_timeout` / `lock_timeout` guards, and no separation between API and Worker pool sizing.
2. **Per-request S3 client churn & blocking local I/O**: `backend/app/services/storage_svc.py` instantiates and tears down an `aioboto3` S3 client context manager on every presign, upload, download, and delete call, and performs synchronous `Path.mkdir` / `Path.is_file` checks on the asyncio event loop without guarding against accidental `local` storage in production.
3. **Missing hot-path composite/partial indexes, ORM drift & 32-bit advisory lock collisions**: High-frequency queries on `edit_sessions`, `tool_runs`, `execution_plans`, `batch_jobs`, and `batch_job_items` lack targeted composite/partial indexes; `models/revision.py` omits `UniqueConstraint("session_id", "revision_number")` present in migration `0007` while keeping a redundant single-column `session_id` index; and `quota_svc.py` hashes session advisory locks into a signed 32-bit integer prone to collisions at scale.
4. **Full-row Python aggregation & heavyweight JSONB loading**: `usage_svc.py` loads every `ToolRun` row (including `input_params` and `result_data` JSONB) over 30–90 days into Python memory; `revision_svc.py` loads full `Revision.document` JSONB blobs for tree traversal, undo path resolution, and branch duplicate checks; and `asset_access_svc.py` runs full Pydantic `LayerDocument.model_validate` solely to extract asset UUIDs.
5. **Unbounded `pyvips` cache/threads, scalar Python BlurHash & PSD PNG round-trips**: `image_svc.py` and `render_svc.py` leave libvips cache and thread concurrency unbounded; `compute_blurhash` executes a 4-nested Python loop (~30ms holding the GIL); and `psd_svc.py` encodes/decodes every layer through intermediate PNG bytes and writes uncompressed `raw` PSD channels.

## What Changes

- **PgBouncer-ready database engine & timeout protection** (`backend/app/core/database.py`): Configure `pool_recycle=1800`, support PgBouncer Transaction Pooling mode (`connect_args={"statement_cache_size": 0, "command_timeout": 15.0, "server_settings": {"statement_timeout": "15000", "lock_timeout": "5000"}}`), and expose engine/pool configuration helpers enabling split API vs. Worker pool parameters.
- **Process-level S3 client singleton & async local filesystem guards** (`backend/app/services/storage_svc.py`): Manage a long-lived `aioboto3` S3 client via `AsyncExitStack` with `startup()` / `shutdown()` lifecycle hooks and `botocore.config.Config(max_pool_connections=100, retries={"max_attempts": 3, "mode": "adaptive"}, connect_timeout=5, read_timeout=30)`; replace synchronous `mkdir`/`is_file` with `aiofiles.os.makedirs` / `aiofiles.os.path.isfile`; add `ensure_production_storage_configured()` to block accidental `local` storage in production.
- **Schema denormalization, 6 concurrent index groups, ORM drift fix & 64-bit advisory locks** (`backend/app/models/**`, `backend/alembic/versions/**`, `backend/app/services/quota_svc.py`):
  - Sync `models/revision.py` with `UniqueConstraint("session_id", "revision_number", name="uq_revisions_session_revision_number")` and drop redundant single-column `session_id` index.
  - Add Alembic migration adding denormalized `user_id`, `estimated_cost`, `duration_ms`, `provider_source` columns to `tool_runs` (with backfill) and creating 6 high-frequency composite/partial index groups via `CREATE INDEX CONCURRENTLY`.
  - Upgrade `quota_svc.py` session and user locks to 64-bit single-argument `pg_advisory_xact_lock(int64)` using domain-separated `blake2b(..., digest_size=8)`.
- **SQL pushdown usage analytics & lightweight revision/asset reads** (`backend/app/services/usage_svc.py`, `backend/app/services/revision_svc.py`, `backend/app/services/asset_access_svc.py`):
  - Push 7/30/90-day daily, per-tool, and per-source aggregations to PostgreSQL `GROUP BY` + `FILTER (WHERE status = ...)`, query `recent_runs` separately with `LIMIT 15` without JSONB columns, and cache summaries in Redis for 30–60s.
  - Defer `Revision.document` in `get_revision_tree` and `revert_to_revision` metadata walks, replace branch duplicate scans in `fork_revision_branch` with `SELECT 1 ... LIMIT 1`, add `list_recent_revision_summaries(db, session_id, limit=5)`, and document the Keyframe + RFC 6902 Delta compression roadmap.
  - Traverse `document.get("layers", [])` directly in `asset_access_svc.py` to collect asset UUIDs without full `LayerDocument.model_validate`.
- **Bounded `pyvips` runtime, 100x vectorized BlurHash & zero-PNG PackBits PSD export** (`backend/app/services/image_svc.py`, `backend/app/services/render_svc.py`, `backend/app/services/psd_svc.py`):
  - Expose `configure_pyvips_runtime()` (`cache_set_max(50)`, `cache_set_max_mem(128*1024**2)`, `cache_set_max_files(20)`, `concurrency_set(2)`) and a dedicated bounded `ThreadPoolExecutor`.
  - Rewrite `compute_blurhash` with NumPy precomputed cosine basis matrices and a 256-entry sRGB-to-linear LUT (<0.3ms, releases GIL).
  - Eliminate intermediate PNG encode/decode in `export_psd` via `pyvips` `find_trim()` + `write_to_memory()` zero-copy NumPy channel extraction and enable PackBits RLE channel compression (60–85% peak memory and file size reduction).
- **Contract preservation**: All existing `LayerDocument`, `ToolSpec`, and REST response schemas remain 100% backward-compatible.

## Capabilities

### New Capabilities

- (None; all enhancements refine and harden existing data, storage, usage, and revision capabilities.)

### Modified Capabilities

- `core-data-contract`: adds PgBouncer Transaction Pooling compatibility (`statement_cache_size=0`, `pool_recycle=1800`, statement/lock/command timeouts, API/Worker pool split), denormalized `tool_runs` analytics columns, 6 concurrent composite/partial index groups, ORM/Alembic `Revision` constraint alignment, and 64-bit `blake2b` advisory locks.
- `auth-and-storage`: upgrades `StorageService` to a process-level `aioboto3` S3 client singleton with `startup()`/`shutdown()` lifecycle hooks, adaptive botocore pooling, non-blocking `aiofiles.os` local checks, `ensure_production_storage_configured()` guard, lightweight document UUID traversal in `asset_access_svc`, bounded `pyvips` runtime, vectorized BlurHash, and zero-PNG PackBits RLE PSD export.
- `usage-cost-dashboard`: pushes 7/30/90-day usage and cost aggregations to PostgreSQL `GROUP BY` + `FILTER`, separates `LIMIT 15` recent-run queries from JSONB blobs, and adds 30–60s Redis response caching while keeping `UsageSummaryResponse` schema identical.
- `version-tree-branching`: defers `Revision.document` JSONB loading during tree and revert path traversal, replaces full-history branch duplicate scans with `SELECT 1 ... LIMIT 1`, adds `list_recent_revision_summaries(db, session_id, limit=5)`, and defines the forward-compatible Keyframe + RFC 6902 Delta compression design.

## Impact

- **Wave & Worktree Isolation (Wave 1 — 100% parallel with Frontend, Agent, and Worker worktrees)**:
  - Exclusive file ownership: `backend/app/core/database.py`, `backend/app/models/**`, `backend/alembic/versions/**`, `backend/app/services/storage_svc.py`, `backend/app/services/revision_svc.py`, `backend/app/services/usage_svc.py`, `backend/app/services/image_svc.py`, `backend/app/services/render_svc.py`, `backend/app/services/psd_svc.py`, `backend/app/services/asset_access_svc.py`, `backend/app/services/quota_svc.py`, and their corresponding unit/integration tests under `backend/tests/**`.
  - Zero edits to API routers, FastAPI lifespan wiring (`main.py`), ARQ worker entrypoints, Agent graphs, or frontend files in Wave 1; lifecycle hooks (`storage_service.startup()/shutdown()`, `configure_pyvips_runtime()`, `ensure_production_storage_configured()`) and `list_recent_revision_summaries()` are exposed as clean module interfaces for Wave 2 integration without merge conflicts.
- **Database Migration**: Adds migration `0016_scale_indexes_and_tool_run_denorm.py` (revising `0015_brand_kit_and_batch_logo`) using `op.get_context().autocommit_block()` for non-blocking `CREATE INDEX CONCURRENTLY`.
- **Dependencies**: Uses already-installed `aioboto3`, `aiofiles`, `botocore`, `numpy`, `pyvips`, `redis.asyncio`, and `sqlalchemy`; no new third-party packages required.
