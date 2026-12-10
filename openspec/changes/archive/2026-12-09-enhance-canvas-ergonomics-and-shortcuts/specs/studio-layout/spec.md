## ADDED Requirements

### Requirement: Keyboard Shortcuts Cheatsheet Overlay
The Studio editor SHALL provide a categorized Keyboard Shortcuts Cheatsheet modal (`role="dialog"`, `aria-modal="true"`) accessible via `?`, the `⌘K` Command Palette, and a `BottomBar` trigger (`>= 640px`). It MUST format platform modifiers (`⌘` / `Ctrl`), support `en` and `zh-CN`, stay mutually exclusive with the Command Palette, and restore focus on close.

#### Scenario: Open and dismiss cheatsheet with keyboard
- **WHEN** the user presses `?` while focus is on the Studio canvas (no editable input or modal open)
- **THEN** the Keyboard Shortcuts Cheatsheet modal MUST open showing grouped shortcuts (Tools, Viewport & Zoom, Canvas & Layers, History & Compare, AI & Commands)
- **WHEN** the user presses `Escape` or `?` again
- **THEN** the modal MUST close and restore keyboard focus to the previously focused connected element

#### Scenario: Question mark ignored inside text inputs
- **WHEN** the user types `?` inside the AgentBar composer, Inspector text field, or Command Palette search input
- **THEN** the character MUST be entered into the input normally and the Shortcuts Cheatsheet MUST NOT open

#### Scenario: Mutual exclusion with Command Palette
- **WHEN** the user opens the Shortcuts Cheatsheet via the `⌘K` Command Palette
- **THEN** the Command Palette MUST close before the Shortcuts Cheatsheet opens so the two modals never stack
