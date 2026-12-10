## Context

`AgentPictureFixer` uses FastAPI + SQLAlchemy 2.0 (`asyncpg`) on PostgreSQL 17, Redis 7, `aioboto3` S3 / local storage, and `pyvips` + `pytoshop`/`psd-tools` for raster and PSD processing. Under single-user local development, per-request S3 clients, unbounded libvips caches, full-table Python aggregations, and 32-bit advisory locks remain masked. Under production multi-replica scale (PgBouncer Transaction Pooling, 10k+ concurrent sessions, multi-hundred-revision histories, and large 4K multi-layer PSD exports), these become primary latency, memory, and connection-exhaustion bottlenecks.

This change is scoped to **Wave 1** and owns a strictly disjoint file set so it can be developed and merged in parallel with the Frontend, Agent, and Worker worktrees without merge conflicts.

### Wave 1 Worktree Exclusive File Boundary

| Layer | Exclusive Files (Wave 1 Owned) | Out-of-Scope (Other Waves) |
| --- | --- | --- |
| Database Core | `backend/app/core/database.py` | `backend/app/core/config.py` (read env via `os.getenv` / optional `getattr(settings, ...)` fallback if needed, or keep new pool kwargs optional without touching `config.py`) |
| ORM Models & Migrations | `backend/app/models/revision.py`, `backend/app/models/session.py`, `backend/app/models/tool_run.py`, `backend/app/models/plan.py`, `backend/app/models/batch_job.py`, `backend/alembic/versions/0016_scale_indexes_and_tool_run_denorm.py` | `backend/app/main.py`, `backend/app/api/**` |
| Storage & Access | `backend/app/services/storage_svc.py`, `backend/app/services/asset_access_svc.py` | `backend/app/api/assets.py` |
| Revision, Usage & Quota | `backend/app/services/revision_svc.py`, `backend/app/services/usage_svc.py`, `backend/app/services/quota_svc.py` | `backend/app/worker/**`, `backend/app/agent/**` |
| Media & PSD | `backend/app/services/image_svc.py`, `backend/app/services/render_svc.py`, `backend/app/services/psd_svc.py` | `frontend/**` |
| Tests | New `backend/tests/test_db_pool_and_locks.py` plus domain tests (`test_models.py`, `test_storage.py`, `test_usage_dashboard.py`, `test_revision_branching.py`, `test_image_svc.py`, `test_psd_interop.py`, etc.); **do not modify `backend/tests/test_runtime_hardening.py`** | `backend/tests/test_runtime_hardening.py`, E2E / load-test harnesses in Wave 2+ |

> **Note on `config.py` isolation**: Because `backend/app/core/config.py` is outside Wave 1's exclusive file domain, `database.py`, `storage_svc.py`, `usage_svc.py`, and `image_svc.py` MUST read new scaling toggles safely via `getattr(settings, "<attr>", <env_or_default>)` (with `os.getenv(...)` fallback) so Wave 1 runs standalone with zero edits to `config.py` and seamlessly honors Wave 2 `Settings` fields once merged.

## Goals / Non-Goals

**Goals:**
- Make `asyncpg` engine compatible with PgBouncer Transaction Pooling and enforce bounded connection/statement/lock timeouts plus API vs. Worker pool splitting.
- Eliminate per-call S3 client creation and event-loop-blocking local filesystem syscalls; expose `head_object()` metadata inspection for Wave 2 direct-upload completion; prevent accidental `local` storage in production.
- Eliminate ORM/Alembic constraint drift on `revisions`, denormalize hot analytics columns onto `tool_runs`, create 6 production-safe concurrent composite/partial index groups, and eliminate 32-bit advisory lock hash collisions.
- Push 7/30/90-day usage aggregations into PostgreSQL with Redis caching, defer `Revision.document` on metadata paths, and remove Pydantic validation overhead from asset UUID authorization checks.
- Bound `pyvips` memory/threads, accelerate BlurHash by ~100x with NumPy (<1ms on 32x32), and eliminate PNG round-trips + raw bloat in `export_psd` via PackBits RLE (>=50% size reduction on transparent-margin layers).

**Non-Goals:**
- Wiring `startup()` / `shutdown()` into `backend/app/main.py` or `backend/app/worker/worker.py` (handled in Wave 2 API/Worker integration while Wave 1 guarantees lazy fallback initialization when `startup()` was not explicitly called).
- Implementing RFC 6902 delta compression in this wave (only the architectural design and storage contract are specified here so future waves can adopt it without breaking `Revision`).
- Changing any REST API path, Pydantic response schema (`UsageSummaryResponse`, `RevisionTreeResponse`, `LayerDocument`), or frontend contract.

## Decisions

### 1. PgBouncer Transaction Pooling & Pool Timeout Protection (`backend/app/core/database.py`)

**Decision**:
- Extract a factory `build_async_engine(*, role: Literal["api", "worker"] = "api", database_url: str | None = None, pool_size: int | None = None, max_overflow: int | None = None, pool_timeout: float | None = None, pool_recycle: int = 1800, pgbouncer_mode: bool | None = None) -> AsyncEngine` and construct the module-level `engine` through it.
- Always configure `pool_pre_ping=True` and `pool_recycle=1800` (30 minutes) to proactively retire stale sockets behind NAT/PgBouncer/cloud load balancers.
- Resolve `pgbouncer_mode` from `getattr(settings, "db_pgbouncer_mode", None)` or `os.getenv("DB_PGBOUNCER_MODE", "false").lower() in {"1", "true", "yes"}` (auto-enabled when `?pgbouncer=true` or port `6432` is detected unless explicitly overridden).
- When `pgbouncer_mode=True`, configure `connect_args`:
  ```python
  connect_args = {
      "statement_cache_size": 0,
      "command_timeout": 15.0,
      "server_settings": {
          "statement_timeout": "15000",
          "lock_timeout": "5000",
      },
  }
  ```
  When `pgbouncer_mode=False`, still apply `command_timeout=15.0` and `server_settings={"statement_timeout": "15000", "lock_timeout": "5000"}` so runaway queries and lock waits fail fast in all environments.
- Provide split API/Worker pool defaults via `role` (`"api"` uses `settings.db_pool_size` / `settings.db_max_overflow`; `"worker"` defaults to smaller per-process pool `DB_WORKER_POOL_SIZE` (default `5`) / `DB_WORKER_MAX_OVERFLOW` (default `5`) so ARQ worker replicas do not starve API pods).

**Rationale**: PgBouncer in Transaction Pooling mode multiplexes backend server connections across transactions; `asyncpg`'s default prepared-statement cache causes `InvalidSQLStatementNameError` on connection reuse. Setting `statement_cache_size=0` disables prepared statement caching cleanly without disabling pooling.

### 2. Process-Level S3 Client Singleton, `head_object` & Async Local Storage (`backend/app/services/storage_svc.py`)

**Decision**:
- Maintain an `AsyncExitStack` (`self._exit_stack`) and a cached S3 client (`self._s3_client`) guarded by an `asyncio.Lock` (`self._client_lock`) inside `StorageService`.
- Expose explicit lifecycle hooks:
  - `async def startup(self) -> None`: For non-`local` providers, enters `self._session.client("s3", ..., config=_S3_BOTOCORE_CONFIG)` via `self._exit_stack.enter_async_context(...)` once per process. Idempotent if called multiple times.
  - `async def shutdown(self) -> None`: Closes `self._exit_stack` and resets `self._s3_client = None`.
  - `_ensure_s3_client(self) -> Any`: Returns `self._s3_client` if started; otherwise lazily calls `await self.startup()` under `self._client_lock` so existing callers and tests that do not invoke `startup()` continue to work seamlessly.
- Configure `botocore.config.Config`:
  ```python
  _S3_BOTOCORE_CONFIG = Config(
      max_pool_connections=100,
      retries={"max_attempts": 3, "mode": "adaptive"},
      connect_timeout=5,
      read_timeout=30,
  )
  ```
- Expose `async def head_object(self, storage_key: str) -> dict[str, Any] | None` for Wave 2 `/api/assets/complete` upload verification without downloading the full binary:
  - In `local` mode: invoke `await aiofiles.os.stat(self._get_local_path(storage_key))`; return `None` on `FileNotFoundError`, otherwise return `{"content_length": int(stat_result.st_size), "content_type": mimetypes.guess_type(storage_key)[0] or "application/octet-stream"}`.
  - In S3 mode: invoke `await s3.head_object(Bucket=self.bucket, Key=storage_key)` on the singleton client; return `None` on `ClientError` with HTTP 404 / `404` / `NoSuchKey` / `NotFound`, otherwise return `{"content_length": int(resp.get("ContentLength", 0)), "content_type": str(resp.get("ContentType") or "application/octet-stream")}`.
- In `local` mode:
  - Replace `dest_path.parent.mkdir(parents=True, exist_ok=True)` with `await aiofiles.os.makedirs(dest_path.parent, exist_ok=True)`.
  - Replace `path.is_file()` in `read_file_bytes` and `delete_file` with `await aiofiles.os.path.isfile(path)`.
- Add `def ensure_production_storage_configured(self) -> None` (and module-level helper): raises `RuntimeError` when `settings.env.lower() == "production"` and `self.provider == "local"`, preventing multi-replica production deployments from silently writing to ephemeral container disks.

### 3. Schema Denormalization, Concurrent Index Migration & 64-bit Advisory Locks

#### 3.1 ORM / Alembic Alignment (`backend/app/models/revision.py`)
- Add `UniqueConstraint("session_id", "revision_number", name="uq_revisions_session_revision_number")` to `Revision.__table_args__`.
- Change `Revision.session_id` from `index=True` to `index=False` because the composite unique constraint `(session_id, revision_number)` and `ix_revisions_session_branch (session_id, branch_name)` already cover all `session_id` prefix lookups; drop redundant `ix_revisions_session_id` in migration `0016`.

#### 3.2 `tool_runs` Denormalized Analytics Columns (`backend/app/models/tool_run.py`)
Add 4 nullable/defaulted columns to `ToolRun` to eliminate joining `edit_sessions` and parsing JSONB `result_data` during analytics queries:
- `user_id: Mapped[uuid.UUID | None]` (`UUID(as_uuid=True)`, `ForeignKey("users.id", ondelete="CASCADE")`, nullable during backfill transition, populated on all new inserts and backfilled in migration `0016` from `edit_sessions.user_id`).
- `estimated_cost: Mapped[float]` (`Float` / `Numeric(12, 6)` mapped to `float`, `server_default="0"`, `nullable=False`).
- `duration_ms: Mapped[int | None]` (`Integer`, `nullable=True`).
- `provider_source: Mapped[str | None]` (`String(64)`, `nullable=True`).

> **Backward Compatibility**: Because Wave 1 does not edit API/worker `ToolRun(...)` creation call sites, `user_id` remains nullable at the DB schema level AND migration `0016` backfills all historical rows plus installs a lightweight PostgreSQL `BEFORE INSERT OR UPDATE` trigger `trg_tool_runs_sync_denorm` that automatically populates `user_id` (from `edit_sessions`), `estimated_cost`, `duration_ms`, and `provider_source` (from `result_data`/`started_at`/`finished_at`) whenever any caller inserts/updates a `tool_runs` row without setting those columns explicitly.

#### 3.3 Migration `0016_scale_indexes_and_tool_run_denorm.py` Strategy
- Revises `0015_brand_kit_and_batch_logo`.
- **Phase A (Transactional DDL & Backfill)**:
  1. Add `user_id`, `estimated_cost`, `duration_ms`, `provider_source` columns to `tool_runs`.
  2. Backfill existing `tool_runs` rows from `edit_sessions` and `result_data->'trace'` / `started_at` / `finished_at`.
  3. Install `trg_tool_runs_sync_denorm` trigger so any writer that omits the denormalized columns stays synchronized.
- **Phase B (Non-Blocking Index DDL via `with op.get_context().autocommit_block():`)**:
  PostgreSQL forbids `CREATE INDEX CONCURRENTLY` / `DROP INDEX CONCURRENTLY` inside a transaction block. Using `op.get_context().autocommit_block()` executes each index statement outside a transaction with `IF NOT EXISTS` / `IF EXISTS` for idempotency and zero write locks on production tables:
  1. `ix_edit_sessions_user_updated_desc`: `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_edit_sessions_user_updated_desc ON edit_sessions (user_id, updated_at DESC)`
  2. `ix_tool_runs_session_active_created`: `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_tool_runs_session_active_created ON tool_runs (session_id, created_at) WHERE status IN ('queued', 'running')`
  3. `ix_tool_runs_user_created_desc`: `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_tool_runs_user_created_desc ON tool_runs (user_id, created_at DESC)`
  4. `ix_execution_plans_session_created_id_desc`: `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_execution_plans_session_created_id_desc ON execution_plans (session_id, created_at DESC, id DESC)`
  5. `ix_batch_jobs_user_created_desc` & `ix_batch_jobs_user_active`:
     - `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_batch_jobs_user_created_desc ON batch_jobs (user_id, created_at DESC)`
     - `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_batch_jobs_user_active ON batch_jobs (user_id) WHERE status IN ('queued', 'running')`
  6. `uq_batch_job_items_job_item_index`: `CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_batch_job_items_job_item_index ON batch_job_items (batch_job_id, item_index)`
  7. Drop redundant `ix_revisions_session_id`: `DROP INDEX CONCURRENTLY IF EXISTS ix_revisions_session_id`
- Reflect all 6 index groups in the corresponding ORM models (`session.py`, `tool_run.py`, `plan.py`, `batch_job.py`) using `Index(..., postgresql_where=...)` so `alembic check` reports zero drift.
- **`downgrade()` Symmetry**: Inside `with op.get_context().autocommit_block():`, execute `DROP INDEX CONCURRENTLY IF EXISTS ...` for all 6 index groups AND restore the original single-column index via `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_revisions_session_id ON revisions (session_id)` (likewise inside `autocommit_block()`), then drop the trigger, trigger function, and denormalized columns on `tool_runs`.

#### 3.4 64-bit Single-Argument Advisory Locks (`backend/app/services/quota_svc.py`)
- Replace 32-bit `int.from_bytes(session_id.bytes[:4], "big", signed=True)` + two-arg `pg_advisory_xact_lock(1, key)` with domain-separated 64-bit `blake2b`:
  ```python
  def _advisory_lock_int64(namespace: bytes, entity_id: uuid.UUID) -> int:
      digest = hashlib.blake2b(namespace + entity_id.bytes, digest_size=8).digest()
      return int.from_bytes(digest, "big", signed=True)
  ```
- `_session_lock_key(session_id)` uses `namespace=b"session_slot:"` and calls `select(func.pg_advisory_xact_lock(_session_lock_key(session_id)))`.
- `_advisory_key(user_id)` uses `namespace=b"user_queue:"` and calls `select(func.pg_advisory_xact_lock(_advisory_key(user_id)))`.
- Birthday-bound collision probability drops from ~1% at ~9,300 concurrent sessions (32-bit) to $< 10^{-11}$ at 100,000 concurrent sessions (64-bit), while domain prefixes prevent cross-namespace collisions between session and user locks.

### 4. SQL Pushdown Aggregation & Lightweight Revision/Asset Reads

#### 4.1 `usage_svc.py` SQL Pushdown + Redis Caching
- Replace the full-ORM `select(ToolRun)...all()` scan with 5 narrow SQL aggregation queries leveraging `ix_tool_runs_user_created_desc`:
  1. **Totals & Daily series**: `GROUP BY (ToolRun.created_at AT TIME ZONE 'UTC')::date` using `func.count(ToolRun.id)`, `func.count(ToolRun.id).filter(ToolRun.status == "succeeded")`, `func.count(ToolRun.id).filter(ToolRun.status == "failed")`, `func.coalesce(func.sum(ToolRun.estimated_cost), 0.0)`, and `func.avg(ToolRun.duration_ms)`.
  2. **By-tool breakdown**: `GROUP BY ToolRun.tool_name` with `FILTER (WHERE status = 'succeeded' / 'failed')`, `SUM(estimated_cost)`, `AVG(duration_ms)`.
  3. **By-source breakdown**: `GROUP BY func.coalesce(func.nullif(ToolRun.provider_source, ""), "unknown")` with `COUNT`, `SUM(estimated_cost)`.
  4. **Recent runs (`LIMIT 15`)**: Explicit column projection (`ToolRun.id`, `ToolRun.session_id`, `ToolRun.tool_name`, `ToolRun.status`, `ToolRun.provider_source`, `ToolRun.estimated_cost`, `ToolRun.duration_ms`, `ToolRun.created_at`) — never selecting `input_params`, `result_data`, or `error_params` JSONB.
  5. **Live queue counts**: Combined single query using `FILTER (WHERE status = 'queued')` and `FILTER (WHERE status = 'running')` on `ToolRun.user_id == user_id`.
- **Redis Cache (30–60s TTL)**:
  - Resolve the Redis client via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()` so Wave 1 runs cleanly against the existing `queue_svc.get_redis_client()` and automatically adopts Wave 2's dedicated cache Redis pool once available.
  - Cache key: `usage:summary:{user_id}:{days}` with configurable TTL `USAGE_CACHE_TTL_SECONDS` (default `45`, bounded `[30, 60]`).
  - Serialize `UsageSummaryResponse.model_dump_json()` on miss; deserialize with `UsageSummaryResponse.model_validate_json()` on hit.
  - Fail-open: if Redis is unreachable or raises `RedisError`, log a warning and fall through to PostgreSQL without failing the request.

#### 4.2 `revision_svc.py` Lightweight Metadata Queries & Future Delta Roadmap
- Add `list_revisions_metadata(db: AsyncSession, session_id: uuid.UUID) -> list[Revision]` using `.options(defer(Revision.document))` to fetch only lightweight metadata columns (`id`, `session_id`, `revision_number`, `parent_revision_id`, `branch_name`, `is_branch_root`, `preview_asset_id`, `action_summary`, `created_at`).
- Update `get_revision_tree` to call `list_revisions_metadata` instead of `list_revisions` — cutting payload transfer by >95% for sessions with 50+ revisions.
- Update `revert_to_revision` to resolve the target revision ID using deferred metadata rows (`list_revisions_metadata`), then fetch the single target `Revision.document` via `db.get(Revision, resolved_target_id)` only once the target is identified.
- Update `fork_revision_branch` duplicate-name check from loading all revisions (`list_revisions`) to:
  ```python
  exists = await db.scalar(
      select(literal(1))
      .where(Revision.session_id == session_id, Revision.branch_name == clean_name)
      .limit(1)
  )
  ```
  using `ix_revisions_session_branch` for $O(\log N)$ index-only lookup.
- Add `list_recent_revision_summaries(db: AsyncSession, session_id: uuid.UUID, limit: int = 5) -> list[Revision]` querying `ORDER BY Revision.revision_number DESC LIMIT :limit` with `defer(Revision.document)` for fast Agent context and editor summary consumers.
- **Future Keyframe + RFC 6902 Delta Compression Roadmap** (documented contract, deferred execution):
  - Store full `LayerDocument` snapshots on keyframes (`revision_number % 10 == 0` or `is_branch_root == True`), and store RFC 6902 JSON Patch arrays (`document_patch` JSONB + `storage_mode = 'delta'`) on intermediate revisions.
  - Reconstruct any target revision by loading the nearest ancestor keyframe and applying at most 9 sequential patches in memory, bounding worst-case read amplification while reducing JSONB storage footprint by ~80% for long sessions.

#### 4.3 `asset_access_svc.py` Zero-Validation UUID Extraction
- Replace `LayerDocument.model_validate(document)` in `collect_document_asset_ids` for `dict` inputs with lightweight traversal of `document.get("layers", [])`:
  - Iterate `layer` dicts, parse `layer.get("asset_id")` and `layer.get("mask_asset_id")` via `uuid.UUID(str(raw))` (handling existing `uuid.UUID` instances directly and ignoring malformed entries safely).
  - Retain fast path when `isinstance(document, LayerDocument)`.
  - Eliminates Pydantic v2 nested model validation of transforms, color adjustments, and text fields on every asset binary request.

### 5. `pyvips` Runtime Hardening, 100x Vectorized BlurHash & Zero-PNG PackBits PSD Export

#### 5.1 Bounded `pyvips` Runtime & Executor (`image_svc.py`, `render_svc.py`)
- Expose `configure_pyvips_runtime(*, max_ops: int = 50, max_mem_bytes: int = 128 * 1024 * 1024, max_files: int = 20, concurrency: int = 2) -> None` in `image_svc.py` (idempotent, callable at app/worker startup and lazily initialized on first use):
  - `pyvips.cache_set_max(max_ops)`
  - `pyvips.cache_set_max_mem(max_mem_bytes)`
  - `pyvips.cache_set_max_files(max_files)`
  - `pyvips.concurrency_set(concurrency)`
- Expose a module-level bounded `ThreadPoolExecutor` (`get_media_executor()`, `shutdown_media_executor()`) with `max_workers=min(4, max(2, os.cpu_count() or 2))` and `thread_name_prefix="media-vips"` so CPU-heavy `pyvips` / NumPy / PSD work runs off the asyncio event loop without spawning unbounded threads or competing with libvips internal thread pools.

#### 5.2 100x Vectorized BlurHash (`backend/app/services/image_svc.py`)
- Precompute a 256-entry `float64` sRGB-to-linear lookup table `_SRGB_TO_LINEAR_LUT: np.ndarray` at module load.
- Cache cosine basis matrices `(cos_x, cos_y)` keyed by `(width, height, x_comp, y_comp)` via `@functools.lru_cache(maxsize=16)`:
  - `cos_x`: shape `(x_comp, width)` = `np.cos(np.pi * np.arange(x_comp)[:, None] * np.arange(width)[None, :] / width)`
  - `cos_y`: shape `(y_comp, height)` = `np.cos(np.pi * np.arange(y_comp)[:, None] * np.arange(height)[None, :] / height)`
- In `compute_blurhash`:
  1. Convert `thumb.write_to_memory()` to `np.frombuffer(..., dtype=np.uint8).reshape(height, width, 3)`.
  2. Map to linear RGB in one vectorized index lookup: `linear = _SRGB_TO_LINEAR_LUT[pixels]` (shape `(H, W, 3)`).
  3. Compute all DCT factors in a single BLAS-backed tensor contraction: `factors = np.einsum("yh,xw,hwc->yxc", cos_y, cos_x, linear)` (releases the GIL inside NumPy C/BLAS loops), then apply normalization `2.0 / (width * height)` (with `1.0 / (width * height)` for `(0, 0)`).
  4. Encode base83 identically to the existing scalar reference implementation (bit-for-bit or $\pm 1$ LSB identical output on all standard test images, `< 1ms` — target `< 0.3ms` — per 32x32 thumbnail vs ~30ms previously).

#### 5.3 Zero-PNG Round-Trip & PackBits RLE PSD Export (`backend/app/services/render_svc.py`, `backend/app/services/psd_svc.py`)
- Add `render_layer_rgba_image(document, layer, asset_bytes, *, scale=1.0) -> pyvips.Image | None` in `render_svc.py` returning the unencoded 4-band `uchar` `pyvips.Image` directly (keeping `render_layer_rgba(...) -> bytes` as a thin wrapper for backward compatibility).
- In `psd_svc.py`:
  1. Call `render_layer_rgba_image(...)` to obtain the `pyvips.Image` directly with zero PNG encoding or Pillow decoding.
  2. Compute tight non-transparent bounding box via `pyvips`: extract alpha band, check `alpha.max() == 0` (skip empty layer), and call `left, top, trim_w, trim_h = rgba.find_trim(threshold=0, background=[0, 0, 0, 0])` (falling back safely if full-frame).
  3. Crop with `rgba.crop(left, top, trim_w, trim_h)`, call `write_to_memory()`, and wrap with `np.frombuffer(buf, dtype=np.uint8).reshape(trim_h, trim_w, 4)` to slice contiguous R/G/B/A planes (`0, 1, 2, -1`) without Pillow copies.
  4. Implement pure-NumPy/Python **PackBits RLE encoder** (`_packbits_encode_scanline` / `_packbits_encode_channel`) conforming to the Adobe Photoshop File Format Specification (section "Compression = 1 (RLE compressed)"):
     - Encode each scanline with standard PackBits literal (`0..127` → `n+1` bytes) and repeat (`-1..-127` → `1-n` repeats) runs, capped at 128 bytes per run.
     - Emit big-endian 16-bit row byte counts (`>H` per scanline) followed by concatenated encoded scanlines, and pass `compression=enums.Compression.rle` (or inject RLE-compressed `ChannelImageData` directly onto `pytoshop` layer channels when `pytoshop`'s Cython `packbits` extension is absent on Python 3.13).
  5. Verify round-trip interoperability by parsing exported PSDs back through `psd_tools.PSDImage.open(...)` and asserting pixel equality and `>= 50%` file size reduction (typical 60–85%) on transparent-margin layers.

## Risks / Trade-offs

- **Risk: `CREATE INDEX CONCURRENTLY` fails on SQLite or transactional test harnesses** → *Mitigation*: Migration `0016` targets PostgreSQL 17 (the sole supported DB in `config.yaml` and `conftest.py`); unit tests check migration SQL/AST and run `alembic upgrade head` against PostgreSQL.
- **Risk: `pytoshop` Cython `packbits` module unavailable on Python 3.13** → *Mitigation*: Implement our own tested PackBits RLE encoder in `psd_svc.py` (or supply `pytoshop.packbits.encode` / pre-compressed `ChannelImageData` with `Compression.rle`) and verify round-trip decoding with `psd-tools` in `test_psd_interop.py`.
- **Risk: Stale `usage_svc` Redis cache up to 45s after a new tool run** → *Mitigation*: 30–60s eventual consistency is acceptable for an analytics dashboard; cache key is strictly user+window scoped (`usage:summary:{user_id}:{days}`).
- **Risk: `tool_runs` rows inserted without `user_id` by Wave 2 callers before merge** → *Mitigation*: PostgreSQL `BEFORE INSERT OR UPDATE` trigger `trg_tool_runs_sync_denorm` backfills `user_id`, `estimated_cost`, `duration_ms`, and `provider_source` automatically at the database layer.

## Migration Plan

1. Deploy migration `0016_scale_indexes_and_tool_run_denorm.py` via `alembic upgrade head`:
   - Phase A adds nullable/defaulted columns, backfills existing `tool_runs`, and creates the sync trigger.
   - Phase B builds all 6 index groups with `CREATE INDEX CONCURRENTLY IF NOT EXISTS` and drops `ix_revisions_session_id` with `DROP INDEX CONCURRENTLY IF EXISTS` inside `op.get_context().autocommit_block()`.
2. Roll out Wave 1 code; lazy S3 client initialization and `pyvips` auto-configuration ensure safe operation even before Wave 2 wires explicit FastAPI/ARQ lifespan hooks.
3. Rollback: `alembic downgrade 0015_brand_kit_and_batch_logo` executes `DROP INDEX CONCURRENTLY IF EXISTS` for the 6 index groups and `CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_revisions_session_id ON revisions (session_id)` inside `op.get_context().autocommit_block()`, then removes the trigger and denormalized columns.
