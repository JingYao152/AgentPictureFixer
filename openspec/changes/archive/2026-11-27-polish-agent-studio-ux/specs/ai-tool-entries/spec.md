## ADDED Requirements

### Requirement: Categorized Collapsible AI Tool Sections
The `AiToolsPanel` inside the 288px Inspector SHALL organize its 11 direct AI tools into collapsible task categories (Matting & Layers, Local Selection Edits, Scene & Enhancement) with a single shared reference-layer picker state, and SHALL automatically prioritize the local selection category when a committed selection mask is active.

#### Scenario: Tools render in collapsible groups and prioritize active selection
- **WHEN** a committed selection mask exists and the user opens the Inspector AI tab
- **THEN** the 11 tools MUST be grouped into collapsible categories with the selection-based tools section expanded and prioritized at the top.

### Requirement: Contextual Selection Tool Handoff
When a user commits a selection mask and selects a quick local-edit handoff (`Erase Selection` or `Replace Selection`), the editor SHALL open the Inspector AI tab focused on the corresponding tool entry (or execute directly for `Erase Selection` when enabled) with the active layer and selection mask pre-bound.

#### Scenario: Post-selection handoff opens Replace Selection in Inspector
- **WHEN** a selection mask is active and the user clicks the quick `Replace Selection` action
- **THEN** the Inspector MUST switch to the AI tab with the `replace_selection` prompt input focused and ready for submission.
