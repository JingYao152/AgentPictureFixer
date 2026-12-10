# compare-view Specification

## Purpose

Let users judge the effect of the latest committed edit by revealing its predecessor and result in the same canvas viewport.

## ADDED Requirements

### Requirement: Read the Comparison Revision

The session owner SHALL be able to read a specific saved revision as a document snapshot, including its revision summary and renderable asset metadata. The revision MUST belong to the requested session. The fetch MUST be read-only.

#### Scenario: Read a historical snapshot
- **WHEN** the session owner requests a revision containing a layer that was later removed
- **THEN** the snapshot MUST contain that revision's layer and geometry, and its referenced asset MUST be renderable with the owner's existing authorization

#### Scenario: Revision from another session is rejected
- **WHEN** the revision belongs to a different session or the caller does not own the requested session
- **THEN** the request MUST return 404 without revision or asset metadata

### Requirement: Compare the Latest Committed Edit

The editor SHALL offer a persistent left/right split with the parent of the current committed revision on the left and the current committed revision on the right. The sides MUST identify their respective versions. The existing hold-to-compare control SHALL continue to reveal Revision 0 while held.

#### Scenario: Open the comparison after refreshing
- **WHEN** the user commits a color adjustment, reloads the session, and opens the split view
- **THEN** the left side MUST render the parent revision and the right side MUST render the latest revision

#### Scenario: No preceding revision
- **WHEN** the current revision has no parent
- **THEN** the split comparison control MUST indicate that the preceding version is unavailable

#### Scenario: Read failure
- **WHEN** the parent revision or its required image cannot be read
- **THEN** the editor MUST show a comparison load failure and let the user return to the current canvas

### Requirement: Shared Viewport and Read-only Interaction

The divider SHALL be controllable by pointer or keyboard. Both documents MUST share a viewport origin, zoom and pan while rendering within their own canvas boundaries. While the split is active, editor inputs that mutate the document SHALL be disabled. Entering, viewing and leaving the split MUST leave the current revision and undo history unchanged.

#### Scenario: Drag and zoom across a cropped revision
- **WHEN** a user compares two revisions with different canvas dimensions, moves the divider, and zooms or pans
- **THEN** the divider MUST update the visible regions, and both sides MUST apply the same viewport transform while retaining their own canvas boundaries

#### Scenario: New revision during comparison
- **WHEN** the session receives a newer committed revision while split view is open
- **THEN** the editor MUST exit split view and show the new revision
