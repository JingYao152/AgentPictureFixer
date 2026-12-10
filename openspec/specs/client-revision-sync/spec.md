# client-revision-sync Specification

## Purpose

Keeps each editor's local document aligned with the session's single revision chain when saves overlap or several clients edit the same session, without false conflicts or silent overwrites.

## Requirements

### Requirement: Single-flight Document Persistence

An editor SHALL keep at most one document save request in flight. Edits made while a save is in flight SHALL be coalesced and sent only after the in-flight request settles, using the revision id returned by that request as the new base. A conflict caused solely by the editor's own overlapping saves MUST NOT be surfaced to the user. `useDocumentHistory` SHALL track dirty state using a monotonically increasing integer `docVersion` compared against `lastPersistedVersion` instead of calling `JSON.stringify(currentDocument)` during render, and auto-save `PATCH /api/sessions/{session_id}` requests MUST attach an `AbortController` signal and abort on branch switch, session change, or unmount.

#### Scenario: Slow save followed by another edit
- **WHEN** the user edits again while the previous document save is still awaiting a response
- **THEN** the editor MUST wait for that response, resend the latest document with the returned revision id, and MUST NOT show a conflict dialog

#### Scenario: Final server document matches the latest local edit
- **WHEN** a burst of edits ends during an in-flight save
- **THEN** the last request sent after it settles MUST persist the latest local document, and the server revision MUST reflect it

#### Scenario: One save per settled burst
- **WHEN** several edits occur within one debounce window and no save is in flight
- **THEN** exactly one document save request MUST be issued for the coalesced result

#### Scenario: Render-time dirty check avoids JSON serialization
- **WHEN** `useDocumentHistory` re-renders after a committed edit or during preview scrubbing
- **THEN** `isDirty` MUST be computed from `docVersion !== lastPersistedVersion` (or active preview) without calling `JSON.stringify` during render

#### Scenario: Branch switch or unmount aborts in-flight auto-save PATCH
- **WHEN** an auto-save `PATCH` request is in flight and the user switches branches or unmounts the editor
- **THEN** the `AbortController` MUST abort the request without surfacing a spurious persistence error

### Requirement: Only Committed States Persist

The editor SHALL persist only committed document states. Transient previews produced during a continuous gesture, such as an in-progress slider drag or text composition, MUST NOT trigger a save. Releasing the gesture commits the state and makes it eligible for persistence.

#### Scenario: Pausing mid-drag saves nothing

- **WHEN** the user holds a slider mid-drag without releasing it long enough for the debounce interval to elapse
- **THEN** no document save request MUST be sent for the intermediate value.

#### Scenario: Release commits the gesture

- **WHEN** the user releases the slider
- **THEN** exactly one save request MUST persist the committed value.

### Requirement: Cross-client Revision Adoption

Every committed revision SHALL be announced on the session event channel as `revision_updated`, carrying the session id, revision id, and revision number. A client whose local document has no unsaved changes SHALL adopt the announced revision silently. A client with unsaved local edits SHALL keep its local document and present the existing explicit conflict resolution, and MUST NOT overwrite the remote revision without the user's choice. When `onRevisionUpdated` receives an `event.revision_id` matching local `lastSavedRevisionId`, `useEditorAgentSession` MUST skip redundant full `invalidateSessionQueries` refreshes.

#### Scenario: Clean tab adopts a revision from another tab
- **WHEN** another tab or client commits a revision and this tab has no unsaved edits
- **THEN** this tab MUST load the announced revision without a prompt or page refresh

#### Scenario: Dirty tab keeps its edits
- **WHEN** a revision is announced while this tab has unsaved edits
- **THEN** the tab MUST preserve its local document and offer the existing keep-mine or load-latest choice instead of applying either silently

#### Scenario: Own save does not re-prompt
- **WHEN** this tab receives the announcement for the revision its own save just created
- **THEN** it MUST treat the document as already current and MUST NOT show a conflict prompt

#### Scenario: Own saved revision event skips redundant full refresh
- **WHEN** `onRevisionUpdated` receives `{ revision_id: "rev-42" }` matching local `lastSavedRevisionId`
- **THEN** `useEditorAgentSession` MUST skip calling `invalidateSessionQueries`

### Requirement: Controlled SSE Reconnection with Truncated Exponential Backoff and Full Jitter

`useSSE` SHALL store all callbacks in `callbacksRef` so the connection `useEffect` depends only on `[sessionId, baseUrl]`. On transport `error` (non-`MessageEvent`), `useSSE` MUST call `es.close()` and schedule reconnects via Full-Jitter backoff (`random * min(30_000, 1000 * 2 ** attempt)`). After `maxRetries = 10`, it MUST enter `"degraded"` mode with manual `retryConnection()`, resetting attempts on `onopen`.

#### Scenario: Callback identity changes do not tear down an active SSE stream
- **WHEN** the parent component re-renders with new callback functions while `sessionId` and `baseUrl` are unchanged
- **THEN** `useSSE` MUST keep the existing `EventSource` open without reconnecting
- **AND** incoming events MUST invoke the latest callbacks stored in `callbacksRef`

#### Scenario: Transport error closes EventSource and schedules jittered exponential backoff
- **WHEN** the `EventSource` emits a transport-level `error` event
- **THEN** `useSSE` MUST call `es.close()` immediately and schedule a reconnect delay in `[0, min(30_000, 1000 * 2 ** attempt)]`

#### Scenario: Ten consecutive reconnect failures enter degraded mode with manual retry
- **WHEN** 10 consecutive reconnect attempts fail
- **THEN** `useSSE` MUST set `connectionState` to `"degraded"`, stop automatic retries, and allow `retryConnection()` to reset attempts and reconnect

### Requirement: Visibility-Aware SSE Lifecycle and Last-Event-ID Resumption

`useSSE` SHALL listen to `document.visibilitychange`. When hidden for more than `30_000ms`, it MUST close the `EventSource` to release server slots without counting an error. Upon returning to `"visible"`, it MUST reconnect with the last received `last_event_id` query parameter if present. Initial `onopen` MUST NOT trigger an unconditional 5-way `invalidateQueries` burst.

#### Scenario: Hidden tab disconnects cleanly after 30 seconds
- **WHEN** `document.visibilityState` stays `"hidden"` for more than `30_000ms`
- **THEN** `useSSE` MUST close the `EventSource` without incrementing the error retry counter

#### Scenario: Returning tab to visible reconnects with stored last_event_id
- **WHEN** `document.visibilityState` returns to `"visible"` after a visibility-triggered disconnect
- **THEN** `useSSE` MUST reconnect with the stored `last_event_id` query parameter when available

#### Scenario: Initial SSE open does not trigger redundant 5-way query invalidation
- **WHEN** `useEditorAgentSession` establishes its initial SSE connection for a session
- **THEN** `onopen` MUST NOT unconditionally invalidate `session`, `revisions`, `revision-tree`, `agent-messages`, and `plans` queries

### Requirement: QueryClient Caching Defaults and Coalesced Session Query Invalidation

The root `QueryClient` (`App.tsx`) SHALL set `staleTime: 30_000`, `refetchOnWindowFocus: false`, and `retry: 1`. `invalidateSessionQueries` SHALL debounce and deduplicate calls per `sessionId` over a `200ms` window. `onAgentMessage` MUST NOT redundantly invalidate `["agent-messages", sessionId]` after `setQueryData`.

#### Scenario: Burst of SSE events coalesces into a single session invalidation
- **WHEN** `invalidateSessionQueries(queryCache, "sess-1")` is invoked 5 times within `200ms`
- **THEN** `queryCache.invalidateQueries` MUST execute only once per query key (`session`, `revisions`, `revision-tree`) after `200ms`

#### Scenario: Agent message upsert avoids redundant refetch
- **WHEN** `onAgentMessage` updates `["agent-messages", sessionId]` via `queryCache.setQueryData`
- **THEN** it MUST NOT immediately call `queryCache.invalidateQueries({ queryKey: ["agent-messages", sessionId] })`
