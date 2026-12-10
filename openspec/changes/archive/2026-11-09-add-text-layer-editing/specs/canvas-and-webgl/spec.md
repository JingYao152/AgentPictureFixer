# canvas-and-webgl Delta

## ADDED Requirements

### Requirement: Text layer creation and inline editing

The workspace SHALL let the user create and edit text layers directly on the canvas. With the Text tool active, clicking the canvas SHALL create a text layer at the clicked canvas position with default text, font, size, and color, select it, and enter inline editing. Double-clicking an existing text layer with the Select tool SHALL enter inline editing for that layer. Inline editing SHALL commit on Enter or focus loss, insert a newline on Shift+Enter, and cancel on Escape. While editing, the overlay SHALL match the layer's on-screen position, scale, rotation, flip, font metrics, and color, and the underlying canvas text SHALL be hidden to avoid double rendering. Committing SHALL return the workspace to the Select tool with the layer selected. A committed edit SHALL produce exactly one history entry; cancelling SHALL leave the document unchanged. A newly created layer committed with empty text SHALL be removed and MUST NOT produce a history entry. Editing an existing layer to empty text SHALL remove the layer as one history entry. Committed text changes SHALL persist through the existing document save path and SHALL be undoable and redoable. Visible text layers SHALL render with their configured content, font family, font size, font color, opacity, and transform.

#### Scenario: Create a text layer

- **WHEN** the user selects the Text tool and clicks a point on the canvas
- **THEN** a text layer MUST be created at that canvas position, selected, and opened for inline editing.

#### Scenario: Edit an existing text layer

- **WHEN** the user double-clicks a text layer with the Select tool and types new content
- **THEN** committing MUST update the layer content and record exactly one history entry.

#### Scenario: Cancel an inline edit

- **WHEN** the user presses Escape while editing text
- **THEN** the document MUST remain at its prior state and no history entry MUST be added.

#### Scenario: Undo a text edit

- **WHEN** the user presses undo after committing a text edit
- **THEN** the prior text content MUST be restored.

#### Scenario: Empty text layer removal

- **WHEN** a newly created text layer is committed with empty content
- **THEN** the layer MUST be removed and no history entry MUST remain.

#### Scenario: Persistence

- **WHEN** a text edit is committed in an active session
- **THEN** the updated document MUST persist through the existing debounced session save path.

#### Scenario: Text layer rendering

- **WHEN** a visible text layer exists in the document
- **THEN** the canvas MUST render its text with the configured font family, size, color, opacity, and transform.

#### Scenario: Overlay matches the layer transform

- **WHEN** a text layer with non-default scale, rotation, or flip enters inline editing
- **THEN** the editing overlay MUST align with the rendered text on screen.

#### Scenario: Commit returns to Select

- **WHEN** an inline text edit commits
- **THEN** the workspace MUST return to the Select tool with the edited layer still selected.
