# client-revision-sync Delta

## Purpose

Keeps each editor's local document aligned with the session's single revision chain when saves overlap or several clients edit the same session, without false conflicts or silent overwrites.

## ADDED Requirements

### Requirement: Single-flight Document Persistence

An editor SHALL keep at most one document save request in flight. Edits made while a save is in flight SHALL be coalesced and sent only after the in-flight request settles, using the revision id returned by that request as the new base. A conflict caused solely by the editor's own overlapping saves MUST NOT be surfaced to the user.

#### Scenario: Slow save followed by another edit

- **WHEN** the user edits again while the previous document save is still awaiting a response
- **THEN** the editor MUST wait for that response, resend the latest document with the returned revision id, and MUST NOT show a conflict dialog.

#### Scenario: Final server document matches the latest local edit

- **WHEN** a burst of edits ends during an in-flight save
- **THEN** the last request sent after it settles MUST persist the latest local document, and the server revision MUST reflect it.

#### Scenario: One save per settled burst

- **WHEN** several edits occur within one debounce window and no save is in flight
- **THEN** exactly one document save request MUST be issued for the coalesced result.

### Requirement: Only Committed States Persist

The editor SHALL persist only committed document states. Transient previews produced during a continuous gesture, such as an in-progress slider drag or text composition, MUST NOT trigger a save. Releasing the gesture commits the state and makes it eligible for persistence.

#### Scenario: Pausing mid-drag saves nothing

- **WHEN** the user holds a slider mid-drag without releasing it long enough for the debounce interval to elapse
- **THEN** no document save request MUST be sent for the intermediate value.

#### Scenario: Release commits the gesture

- **WHEN** the user releases the slider
- **THEN** exactly one save request MUST persist the committed value.

### Requirement: Cross-client Revision Adoption

Every committed revision SHALL be announced on the session event channel as `revision_updated`, carrying the session id, revision id, and revision number. A client whose local document has no unsaved changes SHALL adopt the announced revision silently. A client with unsaved local edits SHALL keep its local document and present the existing explicit conflict resolution, and MUST NOT overwrite the remote revision without the user's choice.

#### Scenario: Clean tab adopts a revision from another tab

- **WHEN** another tab or client commits a revision and this tab has no unsaved edits
- **THEN** this tab MUST load the announced revision without a prompt or page refresh.

#### Scenario: Dirty tab keeps its edits

- **WHEN** a revision is announced while this tab has unsaved edits
- **THEN** the tab MUST preserve its local document and offer the existing keep-mine or load-latest choice instead of applying either silently.

#### Scenario: Own save does not re-prompt

- **WHEN** this tab receives the announcement for the revision its own save just created
- **THEN** it MUST treat the document as already current and MUST NOT show a conflict prompt.
