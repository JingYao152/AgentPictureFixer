## ADDED Requirements

### Requirement: Per-Turn Compare and One-Click Revert Actions
For every completed AI turn that created revisions with an identifiable `beforeRevisionId` parent, `AgentBar` SHALL expose Hold to Compare, Split Compare, and Revert Before Turn actions on the turn card. Revert MUST flush pending local edits first and MUST be disabled during active AI runs, reverting, or when already on `beforeRevisionId`.

#### Scenario: Completed multi-step AI turn exposes turn-level compare and revert
- **WHEN** an AI ReAct or Plan turn completes after producing revisions `rev-4` and `rev-5` from parent `rev-3`
- **THEN** the turn card MUST display Hold to Compare, Split Compare, and Revert Before Turn actions bound to `beforeRevisionId = rev-3` and `afterRevisionId = rev-5`
- **WHEN** the user clicks Revert Before Turn while idle
- **THEN** the editor MUST flush any pending local edits and restore `rev-3` via the existing revision revert flow

#### Scenario: Revert disabled during active AI execution
- **WHEN** another AI turn is submitting or an async task is `queued` or `running`
- **THEN** the Revert Before Turn button MUST be disabled to prevent concurrent revision conflicts

### Requirement: Collapsed-Drawer Post-AI Quick Action Pill
When a mutating AI edit completes while the AgentBar conversation drawer is collapsed, `StudioBottomDock` SHALL render a dismissible floating glass pill (`PostAiResultPill`) offering Hold to Compare, Split Compare, and Revert Before Turn. The pill MUST clear on a new local edit, new AI turn, branch switch, or Dismiss click.

#### Scenario: Collapsed drawer surfaces quick compare/revert pill on completion
- **WHEN** an async AI edit finishes with a valid `(beforeRevisionId, afterRevisionId)` while the AgentBar drawer is collapsed
- **THEN** `PostAiResultPill` MUST appear in `StudioBottomDock` with Hold to Compare, Split Compare, Revert, and Dismiss actions
- **WHEN** the user clicks Dismiss or starts a subsequent edit
- **THEN** `PostAiResultPill` MUST disappear cleanly
