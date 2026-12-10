## ADDED Requirements

### Requirement: Collapsible Agent Conversation Drawer and Selection Badge
The `AgentBar` SHALL remain a centered floating capsule in its collapsed idle state (480px–600px wide, `text-sm` input, ≥56px above the bottom edge) and SHALL expand upward with spring physics into a bounded conversation drawer displaying user turns, assistant replies, embedded `PlanReviewCard` items, and clickable suggestion chips without displaying internal tool identifiers in the default view. When the session has an active committed selection mask, the input bar SHALL display a toggleable selection context badge indicating whether the selection is attached to the next turn.

#### Scenario: Collapsed idle bar preserves layout bounds
- **WHEN** the conversation drawer is collapsed and no task is running
- **THEN** `AgentBar` MUST maintain 480px–600px width and ≥56px clearance from the bottom viewport edge.

#### Scenario: Submitting a turn expands the conversation drawer
- **WHEN** the user submits a prompt in `AgentBar`
- **THEN** the drawer MUST expand upward to show the user message and the assistant reply or embedded plan card.

#### Scenario: Active selection badge attaches spatial context
- **WHEN** the session has a committed selection mask and the selection badge is active
- **THEN** submitting a turn MUST send `include_selection: true` and allow the user to toggle the badge off for global edits.

### Requirement: Session Revision History Access
The editor SHALL provide a lightweight revision history popover accessible from the top navigation bar that lists persisted revisions with human-readable action summaries and allows reverting to any prior revision.

#### Scenario: User reverts to an earlier revision from history popover
- **WHEN** the user opens the revision history popover and selects an earlier revision to restore
- **THEN** the client MUST invoke the revert endpoint and update the canvas to the restored document without losing prior history entries.
