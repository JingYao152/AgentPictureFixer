# Technical Design: Harden Editor Architecture and Release CI (P0)

## 1. StudioEditorPage Modular Hook Architecture

### 1.1 Current State & Decomposition Boundaries

`frontend/src/pages/editor/StudioEditorPage.tsx` currently spans **1,698 lines** (`StudioEditor` occupies lines 114–1654). Existing lower-level hooks (`useDocumentHistory`, `useSelection`, `useSamHoverPreview`, `useTextEditing`, `useSSE`, `useStudioShortcuts`) already encapsulate individual primitives, but all cross-domain orchestration lives inline in `StudioEditor`.

We extract 5 high-cohesion orchestration hooks into `frontend/src/pages/editor/hooks/` and 2 presentational JSX subcomponents into `frontend/src/pages/editor/components/`:

```text
frontend/src/pages/editor/
├── StudioEditorPage.tsx                 # ≤ 400 lines: session loader + pure layout composition
├── useStudioShortcuts.ts                # existing keyboard shortcut hook
├── components/
│   ├── StudioBottomDock.tsx             # bottom floating prompt/agent dock chrome
│   └── CompareFloatingIsland.tsx        # split-compare floating control pill
├── hooks/
│   ├── useEditorNotices.ts              # ≤ 120 lines: toast queue (EditorToastTone), auto-dismiss, conflict recovery
│   ├── useSplitCompare.ts               # ≤ 300 lines: revisions, split view, clip rects, revert (uses useViewportStore)
│   ├── useEditorSelection.ts            # ≤ 300 lines: brush/SAM selection, handoff to AI tools
│   ├── useEditorAgentSession.ts         # ≤ 380 lines: SSE, agent turns, plans, ReAct trace, drawer
│   ├── useEditorDocumentActions.ts      # ≤ 320 lines: import/paste, layer ops, candidates, export
│   └── __tests__/
│       ├── useEditorNotices.test.ts
│       ├── useSplitCompare.test.ts
│       ├── useEditorSelection.test.ts
│       ├── useEditorAgentSession.test.ts
│       └── useEditorDocumentActions.test.ts
└── __tests__/
    └── StudioEditorPage.test.tsx        # existing integration suite (must remain 100% green)
```

### 1.2 Hook Interface Signatures

All hooks accept a single `Readonly<...Options>` object and return an explicit interface with stable `useCallback` / `useMemo` references so downstream memoized canvas/inspector components avoid unnecessary re-renders.

**Explicit Acyclic Serial Dependency Chain & Store Coupling**:
1. `useEditorNotices` (depends on `history.addRasterLayer`; reuses `EditorToastTone` = `"status" | "error" | "info"`).
2. `useSplitCompare` (depends on `showNotice` from `useEditorNotices` and `useViewportStore` for `isSplitView`, `splitRatio`, `splitZoom`, `splitPanX`, `splitPanY`, `setSplitView`, `setSplitRatio`).
3. `useEditorSelection` (depends on `showNotice` from `useEditorNotices`, `useViewportStore` / active tool state).
4. `useEditorAgentSession` (depends on `showNotice` & `setRecoverableAssetIds` from `useEditorNotices`, `hasSelection` & `includeSelection` from `useEditorSelection`, and `invalidateRevisions` from `useSplitCompare`).
5. `useEditorDocumentActions` (depends on `showNotice` from `useEditorNotices`, `history`, `startCreatingText`, and `candidateAssetIds` from session/document state).

#### `useEditorNotices`
```ts
export interface EditorNotice {
  id: number;
  text: string;
  tone: EditorToastTone; // "status" | "error" | "info"
}

export interface UseEditorNoticesOptions {
  addRasterLayer: (input: { assetId: string; name: string }) => string;
}

export interface UseEditorNoticesResult {
  notice: EditorNotice | null;
  recoverableAssetIds: string[];
  showNotice: (text: string, tone?: EditorToastTone) => void;
  dismissNotice: () => void;
  setRecoverableAssetIds: (ids: string[]) => void;
  handleMountRecoveredAssets: () => void;
}
```
- Encapsulates `NOTICE_AUTO_DISMISS_MS = 4500`, monotonic `noticeSeqRef`, auto-dismiss effect for `tone !== "error"`, and mounting `produced_asset_ids` after `job.revision_conflict`.

#### `useSplitCompare`
```ts
export interface SplitOption {
  value: string;
  label: string;
}

export interface UseSplitCompareOptions {
  sessionId: string;
  currentRevisionId: string | null;
  parentRevisionId: string | null;
  doc: LayerDocument;
  showNotice: (text: string, tone?: "status" | "error") => void;
}

export interface UseSplitCompareResult {
  revisions: RevisionSummary[] | undefined;
  isRevisionsLoading: boolean;
  isRevisionsError: boolean;
  isReverting: boolean;
  originalRevisionId: string | undefined;
  canOpenSplit: boolean;
  showsSplit: boolean;
  isSplitLoading: boolean;
  activeSplitLeftRevisionId: string | null;
  parentRevisionNumber: number | null;
  splitParentDocument: LayerDocument | null;
  parentCanvasWidth: number;
  parentCanvasHeight: number;
  parentAssetUrlMap: Record<string, string>;
  parentAssetMetadataMap: Record<string, AssetMetadata>;
  splitLeftClip: { x: number; y: number; width: number; height: number };
  splitRightClip: { x: number; y: number; width: number; height: number };
  splitOptions: SplitOption[];
  openSplitForRevision: (requestedRevisionId?: string | null) => void;
  handleToggleSplit: () => void;
  handleRevertRevision: (revisionId: string) => void;
  invalidateRevisions: () => void;
  handleDividerPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleDividerPointerMove: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleDividerPointerUp: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleDividerKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => void;
}
```
- Owns `["revisions", sessionId]` and `["revision", sessionId, activeSplitLeftRevisionId]` (`staleTime: Infinity`) queries, `revertMutation`, viewport store split state (`isSplitView`, `splitRatio`, `splitZoom`, `splitPanX`), and both auto-exit `useEffect` guards (revision advanced or fetch error).

#### `useEditorSelection`
```ts
export interface UseEditorSelectionOptions {
  sessionId: string;
  currentRevisionId: string | null;
  activeLayer: LayerNode | null;
  isEditingPaused: boolean;
  showNotice: (text: string, tone?: "status" | "error") => void;
}

export interface UseEditorSelectionResult {
  brushRef: RefObject<BrushMaskHandle | null>;
  selection: SelectionState | null | undefined;
  hasSelection: boolean;
  includeSelection: boolean;
  toggleIncludeSelection: () => void;
  localSelectionHistory: BrushLocalHistory;
  isApplyingSelection: boolean;
  isClearingSelection: boolean;
  pendingSegmentPoint: { x: number; y: number } | null;
  samHoverPreview: ReturnType<typeof useSamHoverPreview>;
  inspectorTabRequest: { tab: "adjustments" | "layers" | "ai"; seq: number } | null;
  focusedAiTool: FocusedAiToolTarget | null;
  handleSelectionHistoryChange: (history: BrushLocalHistory) => void;
  handleClearSelection: () => void;
  handleInvertSelection: () => void;
  handleCancelSelection: () => void;
  handleApplySelection: () => Promise<void>;
  handleUndoSelection: () => Promise<void>;
  handleRedoSelection: () => Promise<void>;
  handleClearCommittedSelection: () => Promise<void>;
  handleSelectionToolHandoff: (tool: "erase_selection" | "replace_selection") => void;
  handleSelectionPointClick: (point: { x: number; y: number }) => Promise<void>;
}
```

#### `useEditorAgentSession`
```ts
export interface UseEditorAgentSessionOptions {
  sessionId: string;
  hasSelection: boolean;
  includeSelection: boolean;
  isEditingPaused: boolean;
  showNotice: (text: string, tone?: "status" | "error") => void;
  setRecoverableAssetIds: (ids: string[]) => void;
  onCandidatesProduced: () => void;
}

export interface UseEditorAgentSessionResult {
  activeTask: ToolRunEvent | null;
  isConnected: boolean;
  seedActiveTask: (task: ToolRunEvent) => void;
  messages: AgentMessageResponse[];
  activePlan: PlanResponse | null;
  dismissPlan: () => void;
  agentMode: AgentExecutionMode;
  setAgentMode: (mode: AgentExecutionMode) => void;
  liveReactSteps: ReactTraceItem[];
  isSubmittingTurn: boolean;
  effectiveDrawerExpanded: boolean;
  showStandalonePlan: boolean;
  handleDrawerExpandedChange: (open: boolean) => void;
  handleGenerate: (promptText: string, nextIncludeSelection?: boolean) => Promise<boolean>;
  handleCancelTurn: () => void;
  handleCancelTask: () => Promise<void>;
  handleConfirmPlan: (planId?: string) => Promise<void>;
  handleCancelPlan: (planId?: string) => Promise<void>;
  handleRetryPlan: (planId?: string) => Promise<void>;
}
```
- Consolidates `useSSE`, `["agent-messages", sessionId]`, `["plans", sessionId]`, `turnMutation` + `AbortController`, and automatic drawer collapse when `activeTool === "brush"`.

#### `useEditorDocumentActions`
```ts
export interface UseEditorDocumentActionsOptions {
  sessionId: string;
  doc: LayerDocument;
  activeLayer: LayerNode | null;
  candidateAssetIds: string[];
  isEditingPaused: boolean;
  isTextEditing: boolean;
  hasRevisionConflict: boolean;
  history: Pick<
    ReturnType<typeof useDocumentHistory>,
    | "pushDocument"
    | "previewColor"
    | "commitPreview"
    | "resetColor"
    | "updateLayerTransform"
    | "setLayerOpacity"
    | "toggleLayerVisibility"
    | "setLayerLocked"
    | "setLayerBlendMode"
    | "setLayerMask"
    | "addRasterLayer"
    | "updateTextLayer"
  >;
  startCreatingText: (point: { x: number; y: number }, w: number, h: number) => void;
  showNotice: (text: string, tone?: "status" | "error") => void;
}

export interface UseEditorDocumentActionsResult {
  candidateList: CandidateItem[];
  activeCandidateId: string | null;
  revealCandidates: () => void;
  hideCandidates: () => void;
  isExportModalOpen: boolean;
  openExportModal: () => void;
  closeExportModal: () => void;
  handleImportImageLayer: (file: File, source?: "picker" | "drop" | "paste") => Promise<void>;
  handlePreviewAdjustments: (adj: ColorAdjustments) => void;
  handleCommitAdjustments: () => void;
  handleResetAdjustments: () => void;
  handleUpdateLayer: (layerId: string, partial: Partial<LayerNode>) => void;
  handleStageClick: (event: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => void;
  handleRenameTitle: (nextTitle: string) => Promise<void>;
  handleSelectCandidate: (cand: CandidateItem) => void;
  handleInsertCandidate: (cand: CandidateItem) => void;
  handleExportSingle: (format: ExportFormat, scale: number, quality: number) => Promise<void>;
  handleExportBatchZip: () => Promise<number>;
}
```
- Encapsulates `SUPPORTED_IMAGE_MIME_TYPES`, `MAX_IMAGE_IMPORT_BYTES` (20 MB), global `paste` listener with `isInputFocused` guard, candidate selection/insertion, and single/batch export download helpers.

### 1.3 Line Budget & Invariants
- `StudioEditorPage.tsx`: **≤ 400 lines** (down from 1,698 lines, >76% reduction), with presentational dock & compare-island JSX extracted to `StudioBottomDock.tsx` and `CompareFloatingIsland.tsx`.
- Each extracted hook under `frontend/src/pages/editor/hooks/`: **≤ 380 lines**.
- No behavior change to `LayerDocument` mutations, SSE cache invalidations, keyboard shortcuts, or ARIA attributes.
- Zero circular dependencies between hooks (strictly acyclic serial chain: `useEditorNotices` → `useSplitCompare` / `useEditorSelection` → `useEditorAgentSession` → `useEditorDocumentActions` → `StudioEditorPage`).

---

## 2. CI Pipeline: Bundle Budget, ONNX Lazy-Load Guard & Mock-Mode E2E

### 2.1 Job DAG & Trigger Policy (`.github/workflows/ci.yml`)

```text
  push (main) / pull_request (main) / workflow_dispatch
        │
        ├──▶ backend-verify  (Ruff, Pyright, pytest, OpenAPI drift)
        ├──▶ frontend-verify (Biome, tsc, Vitest, Vite build, check:bundle)
        └──▶ docker-validate (docker compose --profile app config --quiet)
                    │
        ┌───────────┴───────────┐
        ▼                       │
     e2e-mock  (needs: [backend-verify, frontend-verify])
        - services: postgres:17-alpine (ports: 5432:5432), redis:7-alpine (ports: 6379:6379)
        - apt-get install libvips fontconfig fonts-noto-cjk
        - cached Playwright Chromium (pnpm exec playwright install --with-deps chromium)
        - alembic upgrade head
        - uvicorn (VISION_PROVIDER_MODE=mock) + arq worker + vite preview (port 5173)
        - wait for stack readiness (API /api/health, Redis arq:queue:health-check, Web /)
        - E2E_REQUIRE_STACK=1 playwright test e2e/auth.spec.ts e2e/commercial-features.spec.ts e2e/editor-polish.spec.ts
        - upload frontend/test-results/ on failure
```

- **Permissions**: Retain least-privilege `contents: read`.
- **Concurrency**: Retain `ci-${{ github.workflow }}-${{ github.ref }}` with `cancel-in-progress: true`.
- **Gating**: `e2e-mock` runs on every PR to `main`, push to `main`, and `workflow_dispatch`, gated behind `needs: [backend-verify, frontend-verify]` so fast static/unit failures fail early without spinning up Chromium.
- **No Silent Skips**: Existing specs call `stackProblems()` in `test.beforeEach` and `test.skip` when local services are down. In CI, `e2e-mock` MUST set `E2E_REQUIRE_STACK=1` so `assertStackReady()` / `stackProblems()` throws/fails loudly instead of calling `test.skip` if any service fails to boot.

### 2.2 Vite Chunking & Bundle Budget Script (`frontend/scripts/check-bundle-budget.mjs`)

1. **`frontend/vite.config.ts` updates**:
   - Add `build.rollupOptions.output.manualChunks` using strict pnpm package-name matching (parsing the package segment after `node_modules/` / `.pnpm/.../node_modules/`) to split stable vendor libraries out of the entry chunk:
     - `vendor-react`: `react`, `react-dom`, `react-router`, `scheduler`
     - `vendor-konva`: `konva`, `react-konva`
     - `vendor-motion`: `motion` (and `motion-dom` / `motion-utils`; omit unused `framer-motion`)
     - `vendor-query`: `@tanstack/react-query`, `zustand`, `i18next`, `react-i18next`
   - Do **not** include `onnxruntime-web` in any static vendor chunk; preserve dynamic `import("onnxruntime-web")` in `samOnnxPreview.ts` so Vite emits separate lazy `ort*.js` and `ort*.wasm` assets.
   - Add `preview.port: 5173` and `preview.proxy` mirroring `server.proxy` (`/api` and `/mcp` → `http://127.0.0.1:8000`) so `pnpm preview` works seamlessly in `e2e-mock`.

2. **Budget Thresholds (`frontend/scripts/check-bundle-budget.mjs`)**:
   - Reads `frontend/dist/index.html` and `frontend/dist/assets/*`, computing both raw and `zlib.gzipSync` byte sizes.
   - Enforced thresholds:
     | Metric | Current Baseline (pre-split) | Enforced CI Budget |
     | --- | --- | --- |
     | Entry JS chunk (`index-*.js`, gzip) | 361 KB (monolithic) | **≤ 250 KB** |
     | Total initial-load JS (entry + `modulepreload` chunks in `index.html`, gzip) | 361 KB | **≤ 420 KB** |
     | Entry CSS (`index-*.css`, gzip) | 11.2 KB | **≤ 25 KB** |
     | Lazy `ort*.js` / `ort*.wasm` in `dist/index.html` `<script>` / `modulepreload` | 0 references | **0 references** (strictly forbidden) |
     | Static `import ... from "./ort..."` in initial-load JS chunks | lazy dynamic import only | **0 static imports** (Vite `__vite__mapDeps` dynamic-import path strings allowed) |
   - Prints a formatted size report to stdout and exits `1` with actionable error messages on any violation.
   - Registered as `"check:bundle": "node scripts/check-bundle-budget.mjs"` in `frontend/package.json` and executed after `pnpm build` in `frontend-verify`.

---

## 3. Release Readiness Script, CORS/ONNX Serving & Deployment Docs

### 3.1 Zero-Secret Release Readiness CLI (`scripts/release-readiness-check.py`)

A self-contained Python 3.11+ script using only the standard library (`argparse`, `json`, `os`, `pathlib`, `socket`, `ssl`, `subprocess`, `sys`, `urllib.parse`, `urllib.request`, `urllib.error`), with **zero embedded secrets** and strict redaction of any bearer token / session cookie / storage key in logs.

#### CLI & Environment Configuration
| Flag | Env Var Fallback | Default | Purpose |
| --- | --- | --- | --- |
| `--base-url` | `READINESS_BASE_URL` | `http://127.0.0.1:3000` | Public web/reverse-proxy base URL |
| `--api-url` | `READINESS_API_URL` | `{base_url}` | Direct API base URL (if distinct) |
| `--origin` | `READINESS_CORS_ORIGIN` | derived from `--base-url` | Origin header for CORS preflight checks |
| `--auth-token` | `READINESS_AUTH_TOKEN` | `None` | Optional Personal Access Token (PAT) sent as `Authorization: Bearer <token>` |
| `--session-cookie` | `READINESS_SESSION_COOKIE` | `None` | Optional JWT session cookie sent as `Cookie: access_token=<jwt>` |
| `--local-storage-dir` | `LOCAL_STORAGE_DIR` | `./storage` | Local object storage directory for write-probe when `STORAGE_PROVIDER=local` |
| `--require-real-providers` | `READINESS_REQUIRE_REAL_PROVIDERS` | `false` | Fail if provider mode is `mock` or required tasks resolve to mock |
| `--require-sam-onnx` | `READINESS_REQUIRE_SAM_ONNX` | `false` | Fail (instead of warn) if `/api/sessions/segmentation/decoder-model` returns `404` |
| `--check-alembic` | `READINESS_CHECK_ALEMBIC` | `false` | Verify Alembic `current` equals `heads` |
| `--check-storage` | `READINESS_CHECK_STORAGE` | `false` | Verify object storage writability/reachability |
| `--redis-url` | `REDIS_URL` | `None` | Optional Redis URL (`redis://` or `rediss://`, with optional `AUTH` password and DB `SELECT`) to verify `arq:queue:health-check` sentinel |
| `--json` | — | `false` | Emit machine-readable JSON summary report |

#### Check Matrix
1. **Health & SPA Routing (`health`)**:
   - `GET {base_url}/api/health` → HTTP `200`, JSON contains `"message"`.
   - `GET {base_url}/workspace` → HTTP `200`, `Content-Type` starts with `text/html`.
2. **Model Provider Capabilities (`providers`)**:
   - When `--auth-token` (PAT) or `--session-cookie` (JWT) is provided: `GET {api_url}/api/providers/capabilities` → HTTP `200`, parses `mode`, `profile`, `tasks`.
   - When `--require-real-providers` is enabled: fails if neither `--auth-token` nor `--session-cookie` is provided, `mode == "mock"`, or any core task (`generate`, `remove_background`, `inpaint`) has `resolves_to_mock == true`.
   - Without `--require-real-providers`: reports `PASS` (or `SKIP` if no auth credential supplied).
3. **SAM2 `.onnx`, WASM & CORS Headers (`sam_onnx_and_cors`)**:
   - Fetches `{base_url}/index.html` and verifies no `ort` / `.wasm` `<script>` or `modulepreload` leak.
   - Probes nonexistent `.wasm` (`/assets/__readiness_nonexistent__.wasm`) → MUST return `404` (never `200 text/html`).
   - If a built `.wasm` path is provided (`--wasm-path`) or discovered, sends `Accept-Encoding: gzip` → verifies `Content-Type: application/wasm`, `Cache-Control` includes `immutable`, and `Content-Encoding: gzip`.
   - When `--auth-token` or `--session-cookie` is provided, calls `GET {api_url}/api/sessions/segmentation/decoder-model`:
     - `200`: verifies `Content-Type: application/octet-stream`, `len(body) > 0`, and `Cache-Control` present.
     - `404`: emits `WARN` (graceful fallback to SAM Click Mode) unless `--require-sam-onnx` is set (`FAIL`).
   - Sends `OPTIONS {api_url}/api/health` with `Origin: {origin}` and `Access-Control-Request-Method: GET` → under `allow_credentials=True`, strictly verifies `Access-Control-Allow-Origin == {origin}` (rejecting wildcard `*`).
4. **Object Storage (`storage`)**:
   - Reads `STORAGE_PROVIDER` (default `local`):
     - `local`: verifies `--local-storage-dir` (or `LOCAL_STORAGE_DIR` / `./storage`) exists and passes atomic sentinel create + read + unlink check.
     - S3-compatible (`s3`, `r2`, `rustfs`): verifies `STORAGE_BUCKET` and `STORAGE_ENDPOINT_URL` are configured and performs a non-destructive `HEAD`/`GET` reachability probe, treating unsigned HTTP `403` as endpoint reachable (never printing access/secret keys).
5. **Database Migrations & Worker Heartbeat (`migrations_and_worker`)**:
   - Runs `alembic current` and `alembic heads` (via `backend` uv environment or configurable `--alembic-cmd`) and verifies exact single-head alignment (`current == head`).
   - When `--redis-url` is provided, connects over TCP (or TLS via `ssl.create_default_context()` for `rediss://`), sends `AUTH` (if username/password present) and `SELECT` (if DB index > 0), then sends Redis RESP `EXISTS arq:queue:health-check` and asserts `:1` response.

### 3.2 Backend CORS & Nginx `.onnx` Alignment

- **`backend/app/core/config.py` & `backend/app/main.py`**:
  - Add `cors_allow_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"])` to `Settings`, with a `BeforeValidator` / `field_validator` supporting both comma-separated strings and JSON arrays.
  - Automatically normalize `settings.frontend_base_url` via `urllib.parse.urlsplit` (`f"{scheme}://{netloc}"`) and merge it into `CORSMiddleware(allow_origins=...)` so Staging/Production deployments setting `FRONTEND_BASE_URL=https://studio.example.com` work without code edits.
- **`frontend/nginx.conf`**:
  - Add an isolated `location ~* \.onnx$` block setting `default_type application/octet-stream;`, `add_header Cache-Control "public, max-age=2592000, immutable" always;`, and `try_files $uri =404;` — never using `types { ... }` inside the combined static asset block so `mime.types` is preserved for all other extensions.
- **`docs/deployment.md`**:
  - Add **Release Readiness Verification (Staging & Production)** section documenting `CORS_ALLOW_ORIGINS`, `scripts/release-readiness-check.py` flags/exit codes, real provider verification, SAM2 `.onnx` + `.wasm` verification, object storage checks, and Alembic head + worker heartbeat checks.
