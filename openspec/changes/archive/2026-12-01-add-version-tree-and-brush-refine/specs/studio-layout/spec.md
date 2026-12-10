## ADDED Requirements

### Requirement: Inspector History Tab and P0 Selection Hook Alignment
`Inspector.tsx` SHALL extend its tab bar to four tabs (`"adjustments"`, `"layers"`, `"ai"`, `"history"`) within the fixed `288px` right-hand inspector width without horizontal overflow or clipped labels in EN or ZH locales, mounting `VersionTreePanel` inside the `"history"` tab. P0's `useEditorSelection.ts` SHALL extend `inspectorTabRequest` to `{ tab: "adjustments" | "layers" | "ai" | "history"; seq: number } | null`.

#### Scenario: Four-tab Inspector renders cleanly at 288px width
- **WHEN** the user opens the editor Inspector in either EN or ZH locale and selects the `"history"` tab
- **THEN** all four tab triggers MUST fit within `288px` without horizontal overflow and `VersionTreePanel` MUST render the session's revision tree.
