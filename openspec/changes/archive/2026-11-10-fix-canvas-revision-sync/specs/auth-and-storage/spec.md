## ADDED Requirements

### Requirement: Session document updates require a base revision

`PATCH /api/sessions/{session_id}` SHALL require `base_revision_id` whenever it carries a `LayerDocument` update. When the supplied base equals the session's current revision, the system MUST create the new revision and return the updated session. When it does not match, the system MUST return HTTP 409 with a stable revision-conflict error and MUST leave the session document unchanged. Title-only updates MAY omit `base_revision_id`.

#### Scenario: Matching base update succeeds

- **WHEN** a client sends a document update with the session's current revision as `base_revision_id`
- **THEN** the system MUST create a new revision and return the updated session snapshot

#### Scenario: Stale base update is rejected

- **WHEN** a client sends a document update whose `base_revision_id` is not the current revision
- **THEN** the system MUST return HTTP 409 with the current revision in structured error parameters and MUST NOT create a revision

#### Scenario: Title-only update is unaffected

- **WHEN** a client updates only the session title without a document payload
- **THEN** the update MUST succeed without requiring `base_revision_id`

### Requirement: Session asset access follows document references and ownership

The session asset endpoint SHALL serve the session's source asset, candidate assets, and any asset referenced by the session's current document. Every asset read used by session access, single export, batch export, and worker input SHALL verify that the asset belongs to the session owner. An asset outside that set or owned by another user MUST be reported as not found.

#### Scenario: Worker-created layer asset is readable

- **WHEN** the current document references an asset created by a worker or plan step
- **THEN** the session asset endpoint MUST serve that asset to the session owner

#### Scenario: Unreferenced asset is rejected

- **WHEN** a client requests a session asset that is neither the source, a candidate, nor referenced by the current document
- **THEN** the endpoint MUST return not found

#### Scenario: Cross-user asset is rejected

- **WHEN** a client requests or exports an asset owned by another user
- **THEN** the system MUST deny access and MUST NOT include the asset bytes
