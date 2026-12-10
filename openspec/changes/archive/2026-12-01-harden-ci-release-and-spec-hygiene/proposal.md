# Change Proposal: Harden CI Bundle Guard, Release Readiness CLI, Node 22 Engines, and OpenSpec Main-Spec Hygiene

## Why
A full audit of CI tooling, release readiness scripts, and archived 2026-12-01 OpenSpec main specs surfaced two P1 guard bypasses, several P2 configuration/CLI edge cases, and main-spec drift:
1. **Minified Rollup named imports bypass ONNX bundle guard (`frontend/scripts/check-bundle-budget.mjs:77-79`)**: `staticOrtImportRe` and `staticAnyImportRe` use `[^;{}]*?`, which excludes `{` and `}`. Minified Rollup chunks emit `import{r as d,...}from"./..."`, causing both direct named `ort`/`.wasm` imports and nearly all transitive BFS edges to be skipped silently.
2. **`--require-sam-onnx` silently passes without credentials (`scripts/release-readiness-check.py:267-293`)**: Passing `--require-sam-onnx` without `--auth-token` or `--session-cookie` skips `if auth_headers:` and reports `PASS` (exit 0), contradicting `check_providers` (`--require-real-providers`).
3. **Release CLI & config edge cases**: Malformed `--redis-url` ports raise uncaught `ValueError` crashing `--json` mode (`release-readiness-check.py:401,504,600`); `--local-storage-dir` defaults to `./storage` instead of `StorageService`'s `backend/storage` (`:548`); CORS preflight (`:305-311`) omits `Access-Control-Allow-Credentials: true`; `config.py:250-254` merges `frontend_base_url` without rejecting wildcards or non-HTTP(S) schemes.
4. **Undeclared Node 22 requirement (`frontend/package.json`)**: `undici@8.12.3` (loaded by Vitest) crashes on Node 20 (`TypeError: Cannot read properties of undefined (reading 'bind')`), while CI pins Node 22 but `frontend/package.json` lacks `"engines": { "node": ">=22.0.0" }`.
5. **Main-spec drift & `TBD` debt**:
   - `openspec/specs/deployment/spec.md:224` still states `CORS_ALLOW_ORIGINS` merges localhost defaults, whereas `config.py:239-255` replaces them (safer in production).
   - `openspec/specs/workspace-scaffold/spec.md:44-50` still mandates a `304px` right offset for `.studio-canvas`, contradicting full-bleed `inset: 0` in `apple-theme.css:136-138` and `.stitch/DESIGN.md:81`.
   - 8 main specs still have auto-generated `TBD` `## Purpose` headers (`batch-processing-pipeline`, `brand-kit`, `browser-sam2-onnx-preview`, `ci-pipeline`, `eval-record-replay`, `marketing-templates`, `usage-cost-dashboard`, `version-tree-branching`), and `.stitch/DESIGN.md:2` still shows `Project ID: TBD`.

## What Changes
- **Bundle Guard Regex Fix (`ci-pipeline`)**: Fix `staticOrtImportRe` and `staticAnyImportRe` in `frontend/scripts/check-bundle-budget.mjs` to parse minified named, default, namespace, and side-effect ES imports and add unit tests verifying direct and transitive minified leaks fail the check.
- **Release Readiness & CORS Config Hardening (`deployment`)**: Fail `--require-sam-onnx` when credentials are absent; catch `(OSError, ValueError)` on Redis URL parsing; default `--local-storage-dir` to `backend/storage`; verify `Access-Control-Allow-Credentials: true` on CORS preflight; reject wildcard/non-HTTP(S) `frontend_base_url` in `config.py`; align `deployment/spec.md` with replace-defaults CORS behavior.
- **Toolchain Engines & Spec Hygiene (`workspace-scaffold`)**: Declare `"engines": { "node": ">=22.0.0" }` in `frontend/package.json`, remove obsolete `Studio Canvas CSS Offsets` from `workspace-scaffold/spec.md`, and backfill all 8 `TBD` `## Purpose` headers in `openspec/specs/` plus `.stitch/DESIGN.md`.

## Impact
- Affected capabilities: `ci-pipeline`, `deployment`, `workspace-scaffold` (plus `## Purpose` documentation updates across 8 specs in `openspec/specs/`).
- Affected code: `frontend/scripts/check-bundle-budget.mjs`, `frontend/package.json`, `scripts/release-readiness-check.py`, `backend/app/core/config.py`, `backend/tests/test_release_readiness_script.py`, `backend/tests/test_cors.py`, `openspec/specs/*/spec.md`, `.stitch/DESIGN.md`.
