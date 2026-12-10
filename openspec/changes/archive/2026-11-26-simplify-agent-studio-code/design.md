## Context

The audit found roughly 600–800 lines of no-behavior-change duplication and dead code across both ends. The highest-cost duplication is in the API ownership checks, worker handler scaffolding, plan locking/recovery, and frontend layer patching. Existing unit tests cover the worker, plan recovery, plan assembly, and canvas history, which makes mechanical extraction low-risk. `originalDocument`/`isPersisting` and blurhash are not dead: `fix-editor-ux-gaps` will consume them, so they are excluded.

## Goals / Non-Goals

**Goals:**
- Remove duplication with no externally observable behavior change.
- Keep the diff mechanical and reviewable; each extraction has a test or an existing test that covers it.
- Reduce the surface future revision/cancellation changes must touch.

**Non-Goals:**
- No API behavior changes beyond removing the duplicate upload route.
- No database column drops that require a data migration.
- No refactor of WebGL/pyvips dual rendering, the provider adapter layering, row locks, or plan recovery semantics.
- No new abstractions with a single consumer.

## Decisions

### 1. Extract only helpers with ≥3 call sites

- `get_owned_session` dependency replaces the 17 repeated ownership blocks; it raises the existing `SESSION_NOT_FOUND` error so behavior is unchanged.
- `SessionDetailResponse.from_state()` replaces four manual constructions.
- `_lock_plan(db, plan_id)` replaces five identical `with_for_update` reads.
- `_provenance(result)` and `_add_layer(ctx, ...)` replace the repeated worker handler tail.
- `patchLayer(doc, id, updater)` replaces 11 inline immutable updates in the history hook.
- `useCurrentUser()` / `<FullScreenLoader />` replace four copies.

Helpers with only one or two call sites are skipped.

### 2. Delete the duplicate upload endpoint

`/api/sessions/assets/upload` is a line-for-line copy of `/api/assets/upload`. Keep the latter, update the e2e helper, and regenerate the SDK. This is an API surface removal; mark it **BREAKING** in the proposal. The frontend already uses the canonical route.

### 3. Delete only proven-dead exports

Before each deletion, grep the whole repo including tests. Remove `SUPPORTED_LANGUAGES`, `activeScrubber`/`setActiveScrubber`, `resetViewport`, `lastEvent`, and `getSharedColorPipeline` (with its dedicated test). Keep `originalDocument`, `isPersisting`, `blurhash`, and `assetBlurhashMap` because `fix-editor-ux-gaps` will use them. Keep `ToolSpec.handler` removal separate from behavior changes.

### 4. Merge identical worker error branches

The `ProviderTimeoutError` and generic exception branches produce identical event payloads; merge them and branch only on the error code. This is behavior-preserving because the payloads are byte-identical today.

### 5. Declare `aiofiles` and annotate infrastructure

Add the directly imported `aiofiles` dependency to `pyproject.toml`. Add a comment in `docker-compose.yml` that MinIO is unused while `storage_provider=local`, without removing the service.

### 6. Order after the behavior changes

Apply this change after `fix-editor-ux-gaps` so helpers such as Compare's `originalDocument` and blurhash plumbing exist. If applied earlier, exclude those symbols from deletion.

## Risks / Trade-offs

- [Mechanical extraction can alter subtle locking/transaction behavior] → Keep each extraction in its own commit; run the focused test after each; never move code across transaction boundaries.
- [Risky "dead" code may be used by a pending change] → Keep the exclusion list; grep tests and generated SDK before deleting.
- [API removal breaks an unknown client] → The only known caller is an e2e helper; document the removal and regenerate the SDK.
- [Large diff hides a regression] → Prefer many small commits with `ruff`/`pyright`/`pytest` after each group.

## Migration Plan

1. Backend dedup groups, each followed by `uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest`.
2. Remove the duplicate route, update the e2e helper, run `pnpm gen:api`.
3. Frontend dedup/dead-code groups, each followed by `npx @biomejs/biome check --write src && pnpm typecheck` and the relevant tests.
4. Rollback per commit; no data migration.

## Open Questions

无。
