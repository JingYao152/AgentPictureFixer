## ADDED Requirements

### Requirement: Worker completion respects newer revisions

A worker or synchronous plan step that produces a new document SHALL commit it only when the session still matches the revision from which the task was derived. On a mismatch, the worker MUST NOT overwrite the session document, MUST mark the run failed with a stable revision-conflict error, and MUST keep the produced asset recorded so the user can retry. A completed run whose revision was applied MUST emit an event that causes the editor to reconcile the document.

#### Scenario: Completion applies to the expected base

- **WHEN** a worker finishes and the session is still at the revision the task started from
- **THEN** the worker MUST persist the new revision, update the session, and emit the completion event

#### Scenario: Completion conflicts with a newer edit

- **WHEN** a worker finishes and the session has advanced past the task's base revision
- **THEN** the worker MUST fail the run with a revision-conflict error, MUST leave the session document unchanged, and MUST keep the produced asset available for retry

#### Scenario: Completion event triggers reconciliation

- **WHEN** the editor receives a completion event for a revision it has not loaded
- **THEN** the editor MUST fetch and reconcile the session document as defined by the canvas external-revision contract
