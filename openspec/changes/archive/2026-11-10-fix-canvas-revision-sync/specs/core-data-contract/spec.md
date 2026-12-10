## ADDED Requirements

### Requirement: Revision writes use optimistic concurrency

Every document-mutating revision write, including user session updates, worker completions, and synchronous plan steps, SHALL name the base revision from which it was derived. The system MUST apply the write only when the session's current revision still equals that base. When the base no longer matches, the system MUST NOT modify the session document, MUST NOT create a revision, and MUST report the current revision to the caller. The `revisions` table SHALL enforce uniqueness of `(session_id, revision_number)`.

#### Scenario: Stale writer is rejected

- **WHEN** two writers both derive from revision R0 and the first creates R1
- **THEN** the second write MUST be rejected without creating a revision, and the response MUST identify R1 as the current revision

#### Scenario: Worker completion does not overwrite a newer revision

- **WHEN** a worker task derived from R0 finishes after the session has advanced to R1
- **THEN** the worker MUST leave the session at R1, MUST NOT persist its document snapshot, and MUST report a revision conflict

#### Scenario: Duplicate revision number is rejected

- **WHEN** a revision insert would duplicate an existing revision number within the same session
- **THEN** the database constraint MUST reject the insert and the existing document MUST remain unchanged

#### Scenario: Matching base is accepted

- **WHEN** a writer submits from the session's current revision and the session has not advanced
- **THEN** the system MUST create exactly one new revision and advance the session to it
