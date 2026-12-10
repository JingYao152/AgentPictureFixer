## 1. Typed catalogue foundation

- [x] 1.1 Add `frontend/src/i18n/react-i18next.d.ts` augmenting `CustomTypeOptions` with `defaultNS: "translation"` and `resources: { translation: typeof en }`; verify `cd frontend && pnpm typecheck` still passes
- [x] 1.2 Type the key-bearing constants in `Toolbox`, `ThemeToggle`, and `ExportModal` so `t(variable)` accepts literal keys, and add the guarded cast in `resolveErrorMessage` after `i18n.exists()`; verify `cd frontend && pnpm typecheck`
- [x] 1.3 Add the four missing `inspector.hideLayer / showLayer / lockLayer / unlockLayer` keys to both catalogues; verify the type check now accepts the `Inspector` tooltips with `cd frontend && pnpm typecheck && pnpm test src/i18n/__tests__/catalogues.test.ts`

## 2. Authentication and settings copy

- [x] 2.1 Delete `auth.tagline`, remove the `orContinueWith` divider text while keeping the divider line, and shorten `signInWithPassword`, `signInWithCode`, `resetPassword`, `displayNameOptional`, and `verificationCodeOptional` in both catalogues and `AuthPage`; verify `cd frontend && pnpm typecheck`
- [x] 2.2 Delete every `settings.*Description` key and `settings.available`, shorten `emailReadOnly`, `saveProfile`, and `updatePassword`, and remove the "Available" badge from `SettingsPage`; verify `cd frontend && pnpm typecheck`

## 3. Workspace and editor copy

- [x] 3.1 Delete `workspace.generativeHub`, `generativeHubDescription`, `uploadDescription`, `noProjects`, and `noProjectsDescription`; remove the project count badge and the `navWorkspace` current-page span; shorten `createAndGenerate`, `launching`, and `processing` in `WorkspacePage` and `UploadDropzone`; verify `cd frontend && pnpm typecheck`
- [x] 3.2 In `TopNav`, remove the visible brand word (or replace it with `app.shortName`), render the connection indicator only when disconnected, and remove the toolbox shortcut suffix; in `Inspector`, remove the layer count from `layersTab` and shorten `noLayerSelected` / `emptyDocument`; verify `cd frontend && pnpm typecheck`
- [x] 3.3 In `AgentBar`, shorten the six task labels to verbs; in `PlanReviewCard`, delete `planReview.sync` / `aiAsync` and their badge UI, remove the internal `tool_name` line and the duplicate Cancel button, and shorten the title and confirm label; in `CandidateDrawer`, remove the total from the title; shorten `editor.compareHint`; verify `cd frontend && pnpm typecheck` and `grep -rn "planReview.sync\|planReview.aiAsync" frontend/src` returns nothing
- [x] 3.4 In `ExportModal`, replace `exportModal.scale.*` prose options with `1× / 2× / 4×`, shorten the title to "Export", `downloadMaster` to "Download", and `downloadAllCandidates` to a count-free label; verify `cd frontend && pnpm typecheck` and `grep -rn "exportModal.scale" frontend/src` returns nothing

## 4. Literal copy migration

- [x] 4.1 Add `app.name`, `app.shortName`, `auth.emailPlaceholder`, `auth.displayNamePlaceholder`, `settings.avatarUrlPlaceholder`, and a default project title key; replace the hardcoded brand, placeholder, and default-title literals in `AuthPage`, `WorkspacePage`, `UploadDropzone`, `SettingsPage`, and `TopNav`; verify `cd frontend && pnpm typecheck` and `grep -rn "AI Photo Studio\|PixelMaster\|name@example.com" frontend/src --include='*.tsx'` returns nothing
- [x] 4.2 Replace the hardcoded `"Export failed"` / `"Batch export failed"` fallbacks in `StudioEditorPage` with the existing `editor.exportFailed` / `editor.batchExportFailed` keys; verify `cd frontend && pnpm typecheck`

## 5. Tests and verification

- [x] 5.1 Update `StudioEditorPage.test.tsx` to query the prompt input by role and assert status text through `i18n.t(...)` instead of literal English strings; verify `cd frontend && pnpm test src/pages/editor/__tests__/StudioEditorPage.test.tsx`
- [x] 5.2 Add a `TopNav` test asserting no connected-status copy is rendered when `isConnected` is true and that a disconnected state is surfaced; verify `cd frontend && pnpm test src/features/layout/__tests__/TopNav.test.tsx`
- [x] 5.3 Run the full frontend gate; verify `cd frontend && pnpm biome check --write . && pnpm typecheck && pnpm test`
- [x] 5.4 Validate the OpenSpec change; verify `openspec validate quiet-studio-surfaces --strict`
- [x] 5.5 Run `cd frontend && pnpm dev` and check authentication, workspace, editor, and settings in both `English` and `中文`: no raw catalogue keys, no taglines or group descriptions, no visible counts or execution-mode badges, and unchanged error/limit/delete copy
