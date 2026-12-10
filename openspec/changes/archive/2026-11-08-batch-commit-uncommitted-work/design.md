## Context

See `proposal.md` for motivation. The working tree is a single final state produced by several archived changes:

- `2026-11-05-frontend-layout-optimization`
- `2026-11-06-phase-2-commercial-mvp`
- `2026-11-06-extract-app-routing-capability`
- `2026-11-06-fix-editor-tools-scrubber-and-history`
- `2026-11-06-fix-generation-and-studio-layout`
- `2026-11-06-multi-provider-image-generation`
- `2026-11-06-theme-system`
- `2026-11-07-i18n-and-error-codes`
- `2026-11-07-fix-sso-response-typing`
- `2026-11-08-agent-planner-and-plan-engine`
- `2026-11-08-quiet-studio-surfaces`

Because only the final state exists, some files contain hunks from more than one change. The split therefore uses file ownership first and `git add -p` second.

## Goals / Non-Goals

**Goals:**

- Produce a linear, reviewable commit sequence where each commit has one dominant purpose.
- Keep the final tree byte-identical to the current working tree.
- Make every commit message explain its scope and verification.
- Leave `main` untouched until the sequence is reviewed.

**Non-Goals:**

- Reconstructing the exact intermediate state of every archived change.
- Rewriting history or squashing existing commits.
- Pushing to a remote (only when the user asks).

## Decisions

### 1. Branch before committing

Create `backup/uncommitted-2026-11-08` from the current `HEAD` and a working branch `chore/split-uncommitted-work`. The backup branch is a safety net; the working branch carries the new commits. `main` stays at `b74616c` until review.

### 2. Commit order follows dependency, not archive chronology

The sequence is:

1. Tooling and repository hygiene
2. Theme system
3. Stable error codes
4. i18n and copy cleanup
5. Multi-provider generation
6. Auth (OTP / reset / SSO)
7. Assets and session lifecycle
8. Client routing and pages
9. Worker async tools and export
10. Editor crop / sampler / slider / history
11. Agent planner and plan engine
12. OpenSpec archive and spec sync
13. New OpenSpec proposals

Theme before i18n because both touch the preference store and layout chrome. Error codes before feature APIs because every API uses the shared error envelope. Auth before assets because upload and session lifecycle depend on the authenticated user shape.

### 3. Shared files are split by hunk

The following files carry multiple concerns and MUST be staged with `git add -p`:

| File | Concern split |
|---|---|
| `backend/app/core/config.py` | provider registry → auth email/SSO → planner model |
| `backend/app/main.py` | error handlers → assets router |
| `backend/app/models/tool_run.py` | `error_code` → `started_at` |
| `backend/app/schemas/__init__.py` | auth exports → session exports |
| `backend/app/worker/worker.py` | provider provenance → async tool branches → plan continuation |
| `frontend/src/App.tsx` | i18n sync → router shell |
| `frontend/src/features/layout/TopNav.tsx` | theme toggle → language toggle → export |
| `frontend/src/pages/settings/SettingsPage.tsx` | appearance → language → account |
| `frontend/src/features/canvas/CanvasStage.tsx` | theme colors → crop/sampler |
| `frontend/src/features/agent-bar/AgentBar.tsx` | generation → plan status |
| `frontend/src/pages/editor/StudioEditorPage.tsx` | routing shell → crop/sampler wiring → plan wiring |

If a hunk cannot be separated without breaking the file, commit the whole hunk with the earliest commit that needs it and record the coupling in the commit body. Do not leave the file half-staged.

### 4. Generated artifacts follow their contract

`backend/openapi.json` and `frontend/src/api/generated/*` are generated. For each backend contract commit, stage the generated hunks for the endpoints and types introduced by that commit. If hunk separation is impractical, commit the full generated files in the final contract-changing commit (planner) and note that earlier commits are code-only.

### 5. Verification is per commit, full gate at the end

Before each commit:

- Backend batches: `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`.
- Frontend batches: `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`.
- Docs-only batches: `git diff --check` and `openspec validate <change> --strict`.
- Generated-artifact batches: `pnpm typecheck`.

After the last commit, run the full backend and frontend gates once more and confirm `git status` is clean.

### 6. Commit message convention

Use Conventional Commits with a module scope:

```
chore(repo): ...
chore(tooling): ...
feat(theme): ...
feat(api): ...
feat(i18n): ...
feat(providers): ...
feat(auth): ...
feat(assets): ...
feat(client): ...
feat(worker): ...
fix(editor): ...
feat(agent): ...
docs(openspec): ...
refactor(ui): ...
```

Each body states the archived change or user-visible outcome and the verification command.

## Risks / Trade-offs

- **Partial staging mistakes** → review `git diff --cached` before every commit; run the batch gate.
- **Intermediate commits do not build** → group shared wiring with the first consumer; if a commit is intentionally code-only, say so in the body.
- **Generated artifacts drift** → regenerate before the contract commit and stage the matching hunks.
- **Losing work while splitting** → backup branch plus `git stash create` before the first commit.
- **Quiet-surfaces changes are interleaved with i18n** → fold copy cleanup into the i18n commit; do not force a separate empty commit.
- **Tests depend on the final tree** → run targeted tests per batch and the full suite at the end.

## Migration Plan

1. Create the backup branch and working branch.
2. Add ignore rules and commit tooling/docs.
3. Commit feature batches in the order above, verifying each.
4. Regenerate and commit generated artifacts with their contract batches.
5. Commit OpenSpec archive/spec sync and the new proposals.
6. Run the full gates and confirm a clean tree.
7. Push only when the user asks.

## Open Questions

- Should the working branch be merged into `main` as a merge commit or rebased? Deferred until review.
- Should the quiet-surfaces copy cleanup be its own commit if the i18n batch leaves separable hunks? Decide during execution based on the actual hunks.
