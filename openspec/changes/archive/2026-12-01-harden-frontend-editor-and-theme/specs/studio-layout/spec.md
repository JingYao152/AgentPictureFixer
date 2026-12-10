## MODIFIED Requirements

### Requirement: Modular StudioEditorPage Hook and Subcomponent Architecture
`StudioEditorPage.tsx` SHALL remain `<= 400` lines and each extracted hook under `frontend/src/pages/editor/hooks/` (`useEditorDocumentActions.ts`, `useEditorAgentSession.ts`, `useSplitCompare.ts`, etc.) SHALL remain `<= 380` lines by delegating pure formatting, download, SSE normalization, and geometry logic to helper modules under `frontend/src/pages/editor/helpers/`, alongside dedicated presentational subcomponents (`StudioBottomDock`, `CompareFloatingIsland`). Export requests in `useEditorDocumentActions.ts` SHALL use the OpenAPI-generated `SingleExportRequest` and `BatchExportRequest` TypeScript types rather than untyped `Record<string, unknown>` maps. Shared Stitch layout primitives (`StudioPageHeader`, `StatusPill`) SHALL use `Readonly<Props>` interfaces.

#### Scenario: StudioEditorPage and extracted hooks stay within line budgets
- **WHEN** the modular hook and subcomponent refactor is complete
- **THEN** `frontend/src/pages/editor/StudioEditorPage.tsx` MUST contain no more than 400 lines
- **AND** each hook file in `frontend/src/pages/editor/hooks/` MUST contain no more than 380 lines with `Readonly` option interfaces, an explicit acyclic dependency chain, and zero circular dependencies
- **AND** presentational dock and compare-island chrome MUST be delegated to `StudioBottomDock` and `CompareFloatingIsland`

#### Scenario: Extracted hooks preserve all existing editor behaviors
- **WHEN** `pnpm typecheck`, `pnpm exec biome check src`, and `pnpm test` run against the refactored editor
- **THEN** all hook unit tests under `frontend/src/pages/editor/hooks/__tests__/` MUST pass
- **AND** the existing `StudioEditorPage.test.tsx` suite MUST pass without regressions to SSE sync, split compare, selection handoff, clipboard paste import, or export downloads

#### Scenario: Conflict-recovered assets mount via useEditorNotices
- **WHEN** an SSE task error arrives with `error_code === "job.revision_conflict"` and non-empty `params.produced_asset_ids`
- **THEN** `useEditorNotices` MUST reuse `EditorToastTone` (including `"info"`), expose `recoverableAssetIds`, and mount each recovered asset as a new raster layer when `handleMountRecoveredAssets` is invoked

#### Scenario: All editor hooks stay within the 380-line ceiling and use generated export types
- **WHEN** a developer inspects line counts under `frontend/src/pages/editor/hooks/` and runs `pnpm typecheck`
- **THEN** `StudioEditorPage.tsx` MUST be `<= 400` lines, every hook file MUST be `<= 380` lines, and export calls MUST type-check against `SingleExportRequest` and `BatchExportRequest`.
