## ADDED Requirements

### Requirement: External revision reconciliation

When the active session's `current_revision_id` changes because of a worker completion, a plan step, or another client, the workspace SHALL adopt the new document without requiring a page reload. When there are no unsaved local edits, the workspace MUST replace its document with the server document. When unsaved local edits exist, the workspace MUST NOT silently discard either side: it MUST either rebase the local edits onto the new base or surface a conflict requiring an explicit user choice, and MUST NOT overwrite either side until that choice is made. After reconciliation, every layer whose asset was created by the worker or plan MUST render successfully.

#### Scenario: Worker completion appears on the canvas

- **WHEN** a worker completes and the session advances to a revision containing a new layer
- **THEN** the canvas MUST display the new layer without a page reload and the layer's asset MUST load

#### Scenario: Reload shows worker-created layers

- **WHEN** the user reloads the editor after a worker-created revision
- **THEN** the restored document MUST include the new layer and all referenced assets MUST be readable

#### Scenario: Local edits are not silently overwritten

- **WHEN** a remote revision arrives while the user has unsaved local edits
- **THEN** the workspace MUST preserve the local edits, present an explicit conflict-resolution choice, and MUST NOT overwrite either side until the user chooses

#### Scenario: No local edits adopts server state

- **WHEN** a remote revision arrives and the local document has no unsaved changes
- **THEN** the workspace MUST render the server document and reset its local history to that revision
