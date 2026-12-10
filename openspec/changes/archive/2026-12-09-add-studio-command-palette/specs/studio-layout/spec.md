## ADDED Requirements

### Requirement: Studio Command Palette (`⌘K / Ctrl+K`)
The Studio editor SHALL provide a keyboard-first Command Palette triggered by `⌘K` (macOS) or `Ctrl+K` (Windows/Linux) without `Shift` or `Alt`, and via an optional compact responsive trigger button in `TopNav`. The palette SHALL render as an Apple HIG glass dialog (`role="dialog"`, `aria-modal="true"`) with `motion` spring transitions (respecting reduced motion), instant bilingual (`zh-CN` / `en`) cross-language filtering, full keyboard navigation (`ArrowUp`, `ArrowDown`, `Home`, `End`, `Enter`, `Escape`, `Tab` focus trap, and `⌘K / Ctrl+K` toggle-close), and grouped commands covering tools, view/compare, edit/inspector panels, style presets, AI agent modes, and workspace preferences.

#### Scenario: User opens, filters across languages, and executes a command via keyboard
- **GIVEN** the Studio editor is loaded with no blocking modal open and no text input focused
- **WHEN** the user presses `⌘K` (or `Ctrl+K`), types a query in either English or Chinese (e.g. `"export"` or `"导出"`), and presses `Enter`
- **THEN** the Command Palette MUST filter matching commands in real time, execute the highlighted command, and close the palette without stealing focus back from the target surface.

#### Scenario: `⌘K / Ctrl+K` toggles the palette closed and restores focus on cancel
- **GIVEN** the Command Palette is open and focused
- **WHEN** the user presses `⌘K` (or `Ctrl+K`) or `Escape`
- **THEN** the Command Palette MUST close without executing any command and restore focus to the previously focused element.

#### Scenario: Single-key canvas shortcuts and history shortcuts do not leak while open
- **GIVEN** the Command Palette is open
- **WHEN** the user types characters such as `"b"`, `"v"`, or `"Backspace"` into the search input, or presses `⌘Z` / `Ctrl+Z` inside the dialog
- **THEN** canvas tool switching, layer deletion, and document undo/redo shortcuts MUST NOT trigger.

#### Scenario: Split Compare mode keeps palette reachable for View & Preferences only
- **GIVEN** the editor is in Split Compare mode (`isEditingPaused === true`)
- **WHEN** the user presses `⌘K` (or `Ctrl+K`)
- **THEN** the Command Palette MUST open with View & Compare (including Exit Split Compare) and Preferences commands enabled, while Tools, Edit & Panels, Style Presets, and AI Agent commands MUST be disabled.

#### Scenario: Unavailable actions and ineligible preset targets are disabled cleanly
- **GIVEN** the active session cannot undo (`canUndo === false`), or the active layer is absent, locked, or a text layer
- **WHEN** the user opens the Command Palette
- **THEN** Undo and Style Presets (and Reset Color when no non-default adjustments exist) MUST be marked `aria-disabled="true"`, MUST NOT execute on click or `Enter`, and MUST NOT mutate the document or create a revision.

#### Scenario: IME composition does not prematurely execute or close
- **GIVEN** the Command Palette search input is in an active IME composition session (`isComposing === true`)
- **WHEN** the user presses `Enter`, `Escape`, or `⌘K`
- **THEN** the Command Palette MUST NOT execute a command or close.

#### Scenario: Blocking modal or conflict auto-closes the palette
- **GIVEN** the Command Palette is open
- **WHEN** a revision conflict (`revisionConflict !== null`) or blocking modal (`ExportModal`) opens
- **THEN** the Command Palette MUST close automatically rather than stacking over the blocking dialog.
