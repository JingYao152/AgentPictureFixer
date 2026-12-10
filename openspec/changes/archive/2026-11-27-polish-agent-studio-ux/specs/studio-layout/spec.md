## MODIFIED Requirements

### Requirement: Non-Obstructive Expanded Agent Drawer
On desktop viewports (≥ 900px), expanding the AgentBar conversation history or inline plan review card SHALL anchor the expanded conversation drawer panel to a non-centered side/corner dock with bounded width (≤ 380px) and height so the central canvas artboard remains visible while agent actions execute, while keeping the bottom-centered prompt composer anchored in place without horizontally jumping under the user's cursor. Opening the conversation drawer SHALL NOT forcibly dismiss or hide active generated candidate thumbnails (`CandidateDrawer`). Pressing Escape or clicking the collapse trigger SHALL collapse the conversation drawer back to the compact state.

#### Scenario: Expanded plan does not cover canvas center on desktop
- **WHEN** the viewport width is ≥ 900px and the user expands the AgentBar conversation or views a pending plan
- **THEN** the expanded panel MUST render outside the horizontal center of the canvas artboard so the edited artwork remains observable

#### Scenario: Expanded drawer does not shift the composer on desktop
- **WHEN** the viewport width is ≥ 900px and the user expands the AgentBar conversation or submits a turn
- **THEN** the prompt composer capsule MUST remain anchored at its horizontal bottom-center position without jumping to the side rail.

#### Scenario: Candidate drawer remains accessible while conversation is expanded
- **WHEN** generated candidates exist and the user expands the conversation drawer on desktop
- **THEN** the candidate thumbnails MUST remain visible and selectable in the bottom dock above the composer without overlapping the docked conversation drawer.

#### Scenario: Escape collapses expanded agent panel
- **WHEN** the expanded agent panel is open and the user presses Escape
- **THEN** the panel MUST collapse while preserving the composer input text.

## ADDED Requirements

### Requirement: Collision-Free Bottom Dock Stack
All transient bottom-centered studio overlays (`CandidateDrawer`, standalone `PlanReviewCard`, `SelectionToolbar`, crop confirmation bar, and conflict-recovery action bar) SHALL position dynamically above the top edge of the `AgentBar` composer (including when quick prompts or a running task progress bar are shown) and share the same desktop horizontal canvas-center axis (`calc((100% - 288px) / 2)` when the Inspector is docked) so no two bottom islands overlap on desktop or mobile (`≤ 600px`) viewports.

#### Scenario: Transient overlay clears running AgentBar on desktop
- **WHEN** an active tool progress bar or quick-prompt row increases the `AgentBar` height and a transient bottom overlay (`CandidateDrawer`, `SelectionToolbar`, crop confirmation bar, or standalone `PlanReviewCard`) is open
- **THEN** the transient overlay's bottom edge MUST remain strictly above the `AgentBar`'s top edge with positive vertical clearance.

#### Scenario: Narrow mobile viewport avoids Compare and AgentBar overlap
- **WHEN** the viewport width is ≤ 600px
- **THEN** the floating Compare control (`studio-compare-btn`) and the `AgentBar` composer MUST NOT intersect vertically or horizontally.

### Requirement: Auto-Dismissing Interactive Editor Feedback Toast
Transient status and error notifications displayed on the canvas stage SHALL auto-dismiss after a bounded interval for non-error updates, SHALL support manual dismissal, and SHALL render above the bottom dock without intersecting active bottom bars.

#### Scenario: User dismisses or waits out status toast
- **WHEN** a completion notice appears on the editor stage
- **THEN** it MUST be dismissible via a close control and automatically clear after the display timeout.

### Requirement: Enlarged Candidate Inspection Before Commit
`CandidateDrawer` SHALL allow inspecting a candidate image at enlarged preview size without overlapping the candidate image with action labels, and SHALL commit replacement or layer insertion only when the user explicitly selects the corresponding action.

#### Scenario: Inspecting a candidate before applying
- **WHEN** the user opens candidate preview in `CandidateDrawer`
- **THEN** the user MUST be able to view the full unobstructed image and choose either replacing the base or inserting as a new layer without mutating the document prior to confirmation.

### Requirement: Inline Session Title Rename in TopNav
The top navigation bar SHALL allow an editor to edit the active session title inline and persist the updated title to the session record without mutating the `LayerDocument` or creating a new revision.

#### Scenario: Renaming a session from TopNav
- **WHEN** the user activates the session title in `TopNav`, enters a non-empty title, and confirms with Enter or blur
- **THEN** the updated title MUST persist via the session update endpoint and survive page reload without adding a document revision.
