# Technical Design: Harden CI Bundle Guard, Release Readiness CLI, and Spec Hygiene

## 1. Minified ES Import Parsing in `frontend/scripts/check-bundle-budget.mjs:77-79`
Rollup outputs minified named imports without spaces, e.g. `import{r as d,e as f}from"./vendor-abc.js"`.
- Replace the `[^;{}]*?` class with a specifier-capturing static import regex that handles:
  - Side-effect: `import"./chunk.js"`
  - Default / namespace / named / mixed: `import a from"./chunk.js"`, `import*as a from"./chunk.js"`, `import{a as b,c}from"./chunk.js"`, `import a,{b}from"./chunk.js"`
  - Pattern: `/\bimport\s*(?:(?:[\w$*]+(?:\s+as\s+[\w$]+)?|\{[^}]*\}|\s*,\s*)+\s*from\s*)?["']([^"']+)["']/g`
  - Notice: intentionally does NOT match dynamic `import("...")` (because of the `(` immediately after `import`) or Vite's `__vite__mapDeps` string arrays.
- Apply `ortPattern.test(specifier)` to every matched static specifier during BFS traversal across initial JS chunks, ensuring transitive minified leaks are caught.
- Add a Node test script (or Vitest test) running the guard against fixture minified chunks containing `import{x}from"./ort-web.js"` and transitive `import{a}from"./chunk-b.js"` -> `import{b}from"./onnxruntime-web.js"`.

## 2. Release Readiness CLI & `frontend_base_url` Validation
- `scripts/release-readiness-check.py:267-293`:
  - Add `elif require_sam_onnx: issues.append("--require-sam-onnx requires --auth-token or --session-cookie")` so strict mode never silently passes without credentials.
- `scripts/release-readiness-check.py:401,504,600`:
  - Guard `urlsplit(redis_url).port` and catch `(OSError, ValueError)` so malformed URLs/ports emit structured `FAIL` JSON instead of raising a traceback.
- `scripts/release-readiness-check.py:548`:
  - Align `--local-storage-dir` default to `backend/storage` (matching `StorageService` in `backend/app/services/storage_svc.py:26`).
- `scripts/release-readiness-check.py:305-311`:
  - Assert `cors_headers.get("access-control-allow-credentials", "").lower() == "true"` during strict CORS preflight check.
- `backend/app/core/config.py:250-254`:
  - Validate `frontend_base_url` with the same origin validator (`http`/`https` scheme, non-empty host, no `*` wildcard) before appending it to resolved CORS origins.

## 3. Node 22 Engines Declaration & OpenSpec Main-Spec Hygiene
- Add `"engines": { "node": ">=22.0.0" }` to `frontend/package.json` so local developers immediately see why Node 20 fails under `undici@8` / Vitest 5.
- Update `openspec/specs/deployment/spec.md` (`Configurable CORS and ONNX Asset Delivery`) to state that setting `CORS_ALLOW_ORIGINS` replaces localhost defaults while merging the validated `FRONTEND_BASE_URL` origin.
- Remove stale `Studio Canvas CSS Offsets` (`304px` right offset) from `openspec/specs/workspace-scaffold/spec.md` (superseded by full-bleed `inset: 0`).
- Replace the 8 `TBD - created by archiving change...` `## Purpose` lines across `openspec/specs/{batch-processing-pipeline,brand-kit,browser-sam2-onnx-preview,ci-pipeline,eval-record-replay,marketing-templates,usage-cost-dashboard,version-tree-branching}/spec.md` with accurate 1-sentence summaries, and replace `Project ID: TBD` in `.stitch/DESIGN.md:2` with a clear local-extraction note.
