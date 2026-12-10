## 1. Backend API deduplication

- [x] 1.1 Add `get_owned_session` and replace the repeated ownership checks; verify existing API tests pass and non-owned sessions still return 404.
- [x] 1.2 Add `SessionDetailResponse.from_state()` and replace the four manual response constructions; verify response payloads are byte-equivalent in tests.
- [x] 1.3 Remove `/api/sessions/assets/upload`, update the e2e helper to `/api/assets/upload`, and run `pnpm gen:api`; verify upload tests pass against the canonical route.
- [x] 1.4 Run backend lint, type check, and tests after this group.

## 2. Backend service deduplication

- [x] 2.1 Add `_lock_plan(db, plan_id)` and replace the five identical locked reads in `plan_svc`; verify plan lifecycle tests pass.
- [x] 2.2 Add `_load_locked_plan_run` and `_expire_run` to `plan_recovery` and replace the duplicated blocks; verify recovery tests pass.
- [x] 2.3 Add `_provenance(result)` and `_add_layer(ctx, ...)` to the worker and replace the repeated handler tails; verify worker tests produce identical result metadata.
- [x] 2.4 Merge the two identical worker exception branches; verify timeout and generic failure tests emit the same event payloads.
- [x] 2.5 Remove the duplicate `generate_image_with_provenance` from `CloudAPIProvider`; verify provider tests and pyright pass.
- [x] 2.6 Run backend lint, type check, and tests after this group.

## 3. Frontend deduplication

- [x] 3.1 Add `useCurrentUser()` and `<FullScreenLoader />` and replace the four duplicated queries and loaders; verify routing guards and editor loading still work.
- [x] 3.2 Add `patchLayer(doc, id, updater)` and replace the 11 inline layer patches in `useDocumentHistory`; verify history, color, transform, and text tests pass.
- [x] 3.3 Run Biome and TypeScript checks after this group.

## 4. Dead code and contract cleanup

- [x] 4.1 Grep and remove `SUPPORTED_LANGUAGES`, `activeScrubber`/`setActiveScrubber`, `resetViewport`, `lastEvent`, and `getSharedColorPipeline` with its dedicated test; verify no remaining references and frontend tests pass.
- [x] 4.2 Remove unused `ToolSpec.handler`, `SSEEventPayload`, `PlanState`, and `PROVIDER_METHODS`; update or delete tests that only assert their existence; verify pyright and tests pass.
- [x] 4.3 Make `AdjustColorParams` inherit `ColorAdjustments`; verify tool validation tests pass.
- [x] 4.4 Declare `aiofiles` in `pyproject.toml` and comment that MinIO is unused under local storage; verify dependency install and compose config parse.
- [x] 4.5 Keep `originalDocument`, `isPersisting`, `blurhash`, and `assetBlurhashMap` untouched because `fix-editor-ux-gaps` consumes them; verify by grep that no other listed symbol remains.

## 5. Verification

- [x] 5.1 Verify the diff contains no intended behavior change except the removed duplicate upload route; review the API diff and generated SDK.
- [x] 5.2 Run `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest` and `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck`; verify all pass.
- [x] 5.3 Run the existing end-to-end suite and verify no regression.
