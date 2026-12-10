## 1. Safety and branch setup

- [x] 1.1 Create a backup branch and a working branch; verify `git branch --show-current` prints `chore/split-uncommitted-work` and `git branch` lists `backup/uncommitted-2026-11-08`.
- [x] 1.2 Add `.codegraph/` and `dump.rdb` to `.gitignore`; verify `git status --porcelain` no longer lists them.
- [x] 1.3 Run `git stash create` and record the returned SHA as a recovery point; verify the SHA is non-empty.

## 2. Repository hygiene

- [x] 2.1 Commit `chore(repo): add phase-2 blueprint and tooling baseline` with `.gitignore`, `NEXT_PHASE_SPEC.md`, `CONSTITUTION.md`, `frontend/CONSTITUTION.md`, `Justfile`, `frontend/package.json`, `frontend/pnpm-lock.yaml`, `frontend/tsconfig.json`, `frontend/tsconfig.app.json`, `frontend/src/vite-env.d.ts`, `backend/pyproject.toml`, `backend/uv.lock`, and `backend/scripts/`; verify `git diff --check` and `git show --stat HEAD`.

## 3. Localization and error contract

- [x] 3.1 Commit `feat(api): add stable error codes and shared error envelope` with `backend/app/core/errors.py`, `backend/app/schemas/errors.py`, `backend/tests/test_error_codes.py`, `backend/alembic/versions/0004_tool_run_error_code.py`, the `error_code` hunk of `backend/app/models/tool_run.py`, the exception-handler hunk of `backend/app/main.py`, and the `AppError` replacements in `backend/app/api/{auth,sessions,export,plans,events,segmentation}.py`; verify `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_error_codes.py -q`.
- [x] 3.2 Commit `feat(i18n): localize the studio and resolve errors by code` with `frontend/src/i18n/`, `frontend/src/main.tsx`, `frontend/src/components/ui/LanguageToggle.tsx`, `frontend/src/components/ui/__tests__/LanguageToggle.test.tsx`, `frontend/src/stores/usePreferencesStore.ts`, `frontend/src/stores/__tests__/usePreferencesStore.test.ts`, `frontend/src/test/`, `frontend/vite.config.ts`, and the language hunks of `frontend/src/features/layout/TopNav.tsx` and `frontend/src/pages/settings/SettingsPage.tsx`; verify `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`.
- [x] 3.3 Stage the generated error types in `backend/openapi.json` and `frontend/src/api/generated/{sdk,types}.gen.ts`; if the hunks cannot be separated, defer them to task 10.1 and note the coupling in the commit body.

## 4. Theme system

- [x] 4.1 Commit `feat(theme): add light and dark appearance system` with `frontend/index.html`, `frontend/src/styles/apple-theme.css`, `frontend/src/components/ui/ThemeToggle.tsx`, `frontend/src/components/ui/__tests__/ThemeToggle.test.tsx`, `frontend/src/features/theme/useThemeSync.ts`, `frontend/src/features/canvas/useThemeColors.ts`, `frontend/src/features/canvas/__tests__/useThemeColors.test.ts`, and the theme hunks of `frontend/src/features/layout/{TopNav,BottomBar,Toolbox}.tsx`, `frontend/src/features/inspector/Inspector.tsx`, `frontend/src/features/canvas/CanvasStage.tsx`, and `frontend/src/pages/settings/SettingsPage.tsx`; verify `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`.

## 5. Multi-provider generation

- [x] 5.1 Commit `feat(providers): add priority-ordered multi-provider image generation` with `backend/app/providers/adapters.py`, `backend/app/providers/cloud_provider.py`, `backend/tests/test_cloud_provider.py`, `backend/tests/test_providers.py`, the `ProviderConfig` / `image_providers` hunks of `backend/app/core/config.py`, and the provenance hunk of `backend/app/worker/worker.py`; verify `cd backend && uv run pytest tests/test_cloud_provider.py tests/test_providers.py -q`.
- [x] 5.2 Stage the provenance display hunks in `frontend/src/features/agent-bar/AgentBar.tsx` and `frontend/src/features/canvas/CandidateDrawer.tsx`; verify `cd frontend && pnpm typecheck`.

## 6. Authentication

- [x] 6.1 Commit `feat(auth): add email OTP, password reset, and SSO` with `backend/app/models/user.py`, `backend/app/models/__init__.py`, `backend/alembic/versions/0003_auth_sso_and_verification.py`, `backend/app/schemas/auth.py`, the auth-export hunk of `backend/app/schemas/__init__.py`, `backend/app/api/auth.py`, `backend/app/services/email_svc.py`, `backend/app/services/sso_svc.py`, the email/SSO hunks of `backend/app/core/config.py`, and `backend/tests/test_auth.py`; verify `cd backend && uv run pytest tests/test_auth.py -q`.
- [x] 6.2 Commit `feat(auth): add the authentication page` with `frontend/src/pages/auth/`; verify `cd frontend && pnpm typecheck && pnpm test`.

## 7. Assets and session lifecycle

- [x] 7.1 Commit `feat(assets): add local upload and session lifecycle` with `backend/app/api/assets.py`, the assets-router hunks of `backend/app/api/__init__.py` and `backend/app/main.py`, `backend/app/schemas/session.py`, the session-export hunk of `backend/app/schemas/__init__.py`, the upload/sync/patch/delete hunks of `backend/app/api/sessions.py`, and `backend/tests/test_sessions.py`; verify `cd backend && uv run pytest tests/test_sessions.py -q`.
- [x] 7.2 Commit `feat(workspace): add upload dropzone and session cards` with `frontend/src/pages/workspace/UploadDropzone.tsx`, `frontend/src/pages/workspace/SessionCard.tsx`, and the upload/session hunks of `frontend/src/pages/workspace/WorkspacePage.tsx`; verify `cd frontend && pnpm typecheck && pnpm test`.

## 8. Client routing and pages

- [x] 8.1 Commit `feat(client): add multi-page routing and route guards` with `frontend/src/App.tsx`, `frontend/src/routes/AuthGuard.tsx`, `frontend/src/routes/GuestGuard.tsx`, and the remaining hunks of `frontend/src/pages/workspace/WorkspacePage.tsx`, `frontend/src/pages/settings/SettingsPage.tsx`, and `frontend/src/pages/editor/StudioEditorPage.tsx`; verify `cd frontend && pnpm typecheck && pnpm test`.

## 9. Worker async tools and export

- [x] 9.1 Commit `feat(worker): execute all async vision tools and persist revisions` with the async-tool hunks of `backend/app/worker/worker.py`, `backend/app/providers/base.py`, `backend/alembic/versions/0002_tool_run_result.py`, the real-export hunk of `backend/app/api/export.py`, `backend/tests/test_worker.py`, and `backend/tests/test_export.py`; verify `cd backend && uv run pytest tests/test_worker.py tests/test_export.py -q`.
- [x] 9.2 Commit `feat(export): wire the export modal to the real export API` with `frontend/src/features/export/ExportModal.tsx` and the generation hunks of `frontend/src/features/agent-bar/AgentBar.tsx` and `frontend/src/features/canvas/CandidateDrawer.tsx`; verify `cd frontend && pnpm typecheck && pnpm test`.

## 10. Editor tools

- [x] 10.1 Commit `fix(editor): make crop and sampler functional and stabilize history` with `frontend/src/features/canvas/CropOverlay.tsx`, the crop/sampler hunks of `frontend/src/features/canvas/CanvasStage.tsx`, `frontend/src/components/ui/ScrubberSlider.tsx`, `frontend/src/features/inspector/Inspector.tsx`, `frontend/src/features/canvas/useDocumentHistory.ts`, `frontend/src/features/canvas/RasterLayerNode.tsx`, `frontend/src/features/canvas/TextLayerNode.tsx`, `frontend/src/features/canvas/LayerRenderer.tsx`, `frontend/src/features/canvas/LayerTransformer.tsx`, `frontend/src/stores/useViewportStore.ts`, `frontend/src/features/canvas/__tests__/useDocumentHistory.test.tsx`, and the crop/sampler wiring hunk of `frontend/src/pages/editor/StudioEditorPage.tsx`; verify `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`.

## 11. Agent planner and plan engine

- [x] 11.1 Commit `feat(agent): add the LLM planner and readiness-driven plan engine` with `backend/app/agent/graph.py`, `backend/app/agent/planner.py`, `backend/app/agent/plan.py`, `backend/app/services/plan_svc.py`, `backend/app/services/plan_recovery.py`, `backend/app/api/plans.py`, `backend/app/schemas/plan.py`, `backend/app/models/plan.py`, the `started_at` hunk of `backend/app/models/tool_run.py`, the planner hunk of `backend/app/core/config.py`, the plan-continuation hunk of `backend/app/worker/worker.py`, `backend/app/services/queue_svc.py`, `backend/alembic/versions/0005_plan_nullable_base_revision.py`, `backend/alembic/versions/0006_tool_run_started_at.py`, `backend/tests/conftest.py`, `backend/tests/test_agent.py`, `backend/tests/test_planner.py`, `backend/tests/test_plan_assembly.py`, `backend/tests/test_plan_engine.py`, `backend/tests/test_plan_engine_failure.py`, `backend/tests/test_plan_recovery.py`, `backend/tests/test_plans.py`, `backend/tests/test_sync_document_tools.py`, and the plan hunks of `backend/tests/test_worker.py`; verify `cd backend && uv run pytest tests/test_planner.py tests/test_plan_assembly.py tests/test_plan_engine.py tests/test_plan_engine_failure.py tests/test_plan_recovery.py tests/test_plans.py -q`.
- [x] 11.2 Commit `feat(agent): add the live plan review card and SSE plan updates` with `frontend/src/features/agent-bar/PlanReviewCard.tsx`, `frontend/src/features/agent-bar/useSSE.ts`, the plan hunks of `frontend/src/features/agent-bar/AgentBar.tsx` and `frontend/src/pages/editor/StudioEditorPage.tsx`, and the plan types in `frontend/src/api/generated/*`; verify `cd frontend && pnpm typecheck && pnpm test`.

## 12. OpenSpec documentation

- [x] 12.1 Commit `docs(openspec): archive completed changes and sync main specs` with `openspec/changes/archive/` and `openspec/specs/`; verify `openspec validate --all --strict` or, if `--all` is unsupported, validate each archived change with `openspec validate <change> --strict`.
- [x] 12.2 Commit `docs(openspec): propose real vision provider, selection workflow, and export fidelity` with `openspec/changes/2026-11-08-real-vision-provider/`, `openspec/changes/2026-11-08-selection-workflow/`, `openspec/changes/2026-11-08-export-fidelity/`, and `openspec/changes/2026-11-08-batch-commit-uncommitted-work/`; verify `openspec validate 2026-11-08-real-vision-provider --strict && openspec validate 2026-11-08-selection-workflow --strict && openspec validate 2026-11-08-export-fidelity --strict && openspec validate 2026-11-08-batch-commit-uncommitted-work --strict`.

## 13. Final verification

- [x] 13.1 Run the full backend gate: `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`; verify all tests pass.
- [x] 13.2 Run the full frontend gate: `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`; verify all tests pass.
- [x] 13.3 Verify `git status --porcelain` is empty and `git log --oneline -15` shows the expected commit sequence.
- [x] 13.4 Verify the working tree is clean and the recovery stash exists: `git status --porcelain` is empty and `git stash list` contains the backup.
