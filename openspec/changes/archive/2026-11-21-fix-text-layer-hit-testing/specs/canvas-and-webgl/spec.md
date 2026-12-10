## ADDED Requirements

### Requirement: Immediate text layer interactivity after tool switch

When the workspace returns to the Select tool after inline text editing, or when the user switches from the Text tool to Select, every visible, unlocked text layer SHALL be immediately hit-testable. The first click on such a layer MUST select it, and a double-click MUST reopen inline editing. This availability MUST NOT depend on a later canvas redraw, a debounced save, or a revision refresh.

#### Scenario: First double-click after commit reopens the editor

- **WHEN** the user commits an inline text edit and double-clicks the rendered text before any further canvas update
- **THEN** the inline editor MUST reopen with the committed content on that first double-click

#### Scenario: First click after tool switch selects the text layer

- **WHEN** the user switches from the Text tool to Select and clicks a visible unlocked text layer
- **THEN** the layer MUST become the active layer on that first click
