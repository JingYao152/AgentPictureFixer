## ADDED Requirements

### Requirement: Session Revision History and Revert Endpoints
The system SHALL expose `GET /api/sessions/{session_id}/revisions` to list a session's persisted revisions in descending revision order and `POST /api/sessions/{session_id}/revisions/{revision_id}/revert` to restore a prior revision's `LayerDocument` by appending a new forward revision via optimistic concurrency.

#### Scenario: List session revisions
- **WHEN** an authenticated session owner requests `GET /api/sessions/{session_id}/revisions`
- **THEN** the system MUST return `RevisionSummary` items ordered from newest to oldest, including `revision_number`, `parent_revision_id`, `action_summary`, and `created_at`.

#### Scenario: Revert to an earlier revision appends a forward revision
- **WHEN** an authenticated session owner posts to `POST /api/sessions/{session_id}/revisions/{revision_id}/revert` for a revision belonging to that session
- **THEN** the system MUST create a new revision whose `document` matches the target revision's `LayerDocument`, advance `current_revision_id`, and preserve all prior revision rows.

#### Scenario: Cross-session revision revert rejected
- **WHEN** a client attempts to revert to a `revision_id` belonging to a different session
- **THEN** the system MUST reject the request with `session.revision_missing` without modifying the session.
