# error-contract Specification

## Purpose

Gives every API failure a stable, machine-readable identifier so clients can localize and branch on errors without parsing prose, while keeping a human-readable developer fallback on the wire.

## Requirements

### Requirement: Error code on every application error

Every error response produced by an application endpoint SHALL include an `error_code` field: a stable, lowercase, dot-namespaced identifier such as `auth.invalid_credentials` or `session.not_found`. The existing human-readable `detail` string SHALL be preserved in the response.

Request-validation failures produced by the framework SHALL also carry `error_code: "request.validation_failed"`.

#### Scenario: Authentication failure carries a code

- **WHEN** a client submits invalid credentials to `POST /api/auth/login`
- **THEN** the response MUST have status 401, MUST include `error_code` `auth.invalid_credentials`, and MUST still include the existing `detail` text

#### Scenario: Missing resource carries a code

- **WHEN** a client requests a session that does not exist or is not owned by the caller
- **THEN** the response MUST include a `session.*` `error_code` and MUST still include a non-empty `detail`

#### Scenario: Validation failure carries a code

- **WHEN** a client sends a request body that fails schema validation
- **THEN** the response MUST have status 422 and MUST include `error_code` `request.validation_failed`

### Requirement: Structured error parameters

Error responses whose human-readable message embeds variable values SHALL include a `params` object carrying those values by name. Responses whose message is constant SHALL include an empty `params` object.

#### Scenario: Remaining attempts are structured

- **WHEN** a client submits an incorrect verification code and attempts remain
- **THEN** the response MUST include the remaining attempt count under a named key in `params` and MUST NOT require the client to parse it out of `detail`

#### Scenario: Rate-limit countdown is structured

- **WHEN** a client requests a new verification code before the cooldown elapses
- **THEN** the response MUST include the remaining wait in seconds under a named key in `params`

### Requirement: Error code catalogue is the single source of truth

Every `error_code` value the backend emits SHALL be declared in one catalogue. A code SHALL identify one failure condition, SHALL NOT be reused for a different condition, and once released SHALL NOT change meaning. Retiring a failure condition retires its code rather than repointing it.

#### Scenario: Catalogue covers every emitted code

- **WHEN** the backend test suite exercises the application endpoints
- **THEN** every emitted `error_code` MUST exist in the declared catalogue, and the catalogue MUST contain no code that is never emitted

### Requirement: Client resolves errors to localized text

The frontend SHALL resolve an API failure through a single path: a known `error_code` renders the localized message for that code with `params` interpolated; an unknown `error_code` renders the server's `detail`; a failure with no response payload renders a generic localized message.

#### Scenario: Known code renders localized text

- **WHEN** the resolved locale is `zh-CN` and the API returns `auth.invalid_credentials`
- **THEN** the interface MUST display the Simplified Chinese message for that code

#### Scenario: Unknown code falls back to the server message

- **WHEN** the API returns an `error_code` the client catalogue does not contain
- **THEN** the interface MUST display the server's `detail` string rather than a blank or a raw code

#### Scenario: Transport failure renders generic text

- **WHEN** a request fails without an API error payload
- **THEN** the interface MUST display a generic localized failure message

### Requirement: Asynchronous task failures carry codes

Failures reported over the session event stream SHALL carry an `error_code` and `params` alongside the existing human-readable error text. Reconnect snapshots SHALL report the same code as the live event.

#### Scenario: Worker failure is localizable

- **WHEN** an asynchronous tool run fails
- **THEN** the emitted `error` event MUST include an `error_code` and `params`, and the interface MUST render the localized message for that code

#### Scenario: Reconnect preserves the failure code

- **WHEN** a client reconnects to the event stream after a failed run
- **THEN** the snapshot event MUST report the same `error_code` as the original live event

### Requirement: Revision conflicts carry stable codes

A rejected revision write SHALL return a stable error code `session.revision_conflict` with `params` containing the expected base revision and the current revision. A worker run whose result cannot be applied to a newer revision SHALL emit `job.revision_conflict` with the same parameters, plus `produced_asset_ids` listing any assets the run registered before the conflict. These codes SHALL be part of the single error catalogue and localizable by the client.

#### Scenario: Session conflict is localizable

- **WHEN** a `PATCH /api/sessions/{session_id}` document update is rejected because the base revision is stale
- **THEN** the response MUST include `error_code: "session.revision_conflict"` and `params` with the expected and current revision numbers

#### Scenario: Worker conflict is localizable

- **WHEN** a worker cannot apply its result because the session advanced
- **THEN** the emitted error event and the persisted run MUST carry `job.revision_conflict` with the expected and current revision numbers

#### Scenario: Worker conflict reports produced assets

- **WHEN** a worker produced one or more assets before its revision commit was rejected
- **THEN** `params.produced_asset_ids` MUST list those asset ids so the client can offer to apply them to the latest revision.

### Requirement: Execution admission rejection carries a stable code

A submission rejected because the session already has a queued or running asynchronous run SHALL return `session.execution_in_progress` with `params` containing `active_run_id` and `tool_name`. The code SHALL be declared in the error catalogue and resolved to localized text by the client.

#### Scenario: Busy session rejection is localizable

- **WHEN** the client submits an asynchronous tool while another run holds the session
- **THEN** the response MUST include `error_code: "session.execution_in_progress"` and `params.active_run_id`

#### Scenario: Busy session rejection names the active task

- **WHEN** the interface renders that rejection
- **THEN** it MUST show the localized message and identify the active task by its tool name.

### Requirement: Editor gap errors carry stable codes

Unrecognized edit instructions, locked-layer mutations, and rejected mock-source operations SHALL each carry a distinct stable error code from the single catalogue: `plan.instruction_unrecognized`, `layer.locked`, and `task.mock_source_rejected`. The codes SHALL be returned on the API response and on any SSE error event, with structured `params`.

#### Scenario: Unrecognized instruction is localizable

- **WHEN** the planner cannot map an edit instruction to a tool
- **THEN** the response MUST include `plan.instruction_unrecognized` and the original instruction in `params`

#### Scenario: Locked layer error is localizable

- **WHEN** an operation targets a locked layer
- **THEN** the response MUST include `layer.locked` and the layer identifier in `params`

#### Scenario: Mock rejection is localizable

- **WHEN** a selection or extraction task is rejected because only a mock provider is available
- **THEN** the error MUST include `task.mock_source_rejected` and the task name in `params`

### Requirement: Job runtime failures carry stable codes

Tool-run timeout, cancellation, missing runs, queue quota exhaustion, rate-limited providers, and database pool exhaustion SHALL each emit a distinct stable error code from the single error catalogue: `job.timeout`, `job.cancelled`, `job.not_found`, `job.queue_full`, `provider.rate_limited`, and `service.unavailable`. Responses and SSE events SHALL include `params` with the values needed to render the message, such as the tool name, retry delay, queue limit, or acquire timeout.

#### Scenario: Timeout is localizable

- **WHEN** a tool run exceeds its deadline
- **THEN** the run and its error event MUST carry `job.timeout` with the tool name and elapsed deadline in `params`

#### Scenario: Cancellation is localizable

- **WHEN** a run is cancelled
- **THEN** its terminal state and event MUST carry `job.cancelled`

#### Scenario: Queue quota is localizable

- **WHEN** a new run is rejected because the user's queue is full
- **THEN** the response MUST carry `job.queue_full` with the configured limit in `params`

#### Scenario: Rate limit delay is structured

- **WHEN** a provider returns a retry-after delay
- **THEN** the failure or retry event MUST expose the delay in `params` under a named key

#### Scenario: Missing run is localizable

- **WHEN** the owner requests a tool run that does not exist or is not theirs
- **THEN** the response MUST carry `job.not_found` and MUST NOT reveal whether the run belongs to another user

### Requirement: Selection quality failures carry stable codes

The system SHALL declare and emit two stable error codes for selection failures:

- `selection.empty`: a selection mask was produced or resolved but contains no non-zero alpha pixel.
- `selection.grounding_failed`: the configured vision-language model could not localize the described target, so a point-only segmenter could not be invoked.

Both codes SHALL be part of the error catalogue, SHALL carry structured parameters (at minimum the tool name; `selection.grounding_failed` SHALL also carry the original prompt), and SHALL be resolvable to localized frontend text.

#### Scenario: Empty mask surfaces as selection.empty
- **WHEN** a selection step produces an all-zero alpha mask
- **THEN** the tool run and plan MUST fail with `selection.empty` and the plan card MUST display a localized reason.

#### Scenario: Grounding failure surfaces as selection.grounding_failed
- **WHEN** the vision-language model cannot localize the described target
- **THEN** the tool run and plan MUST fail with `selection.grounding_failed` and include the original prompt in `params`.

#### Scenario: New codes are localized
- **WHEN** the resolved locale is `zh-CN` or `en`
- **THEN** both codes MUST render a localized message that tells the user to select the object manually or rephrase the request.

#### Scenario: Pool exhaustion is localizable

- **WHEN** a request cannot acquire a database connection within the configured timeout
- **THEN** the response MUST carry `service.unavailable` with the acquire timeout in `params`

### Requirement: Selection Required Error Code
The error catalogue SHALL declare `selection.required` for requests that invoke a selection-consuming editing tool without an explicit mask asset or an active committed selection on the current revision, and the frontend locale catalogues SHALL provide localized messages for `selection.required`.

#### Scenario: Missing selection emits selection.required
- **WHEN** a client dispatches `erase_selection` or `replace_selection` without a mask and without an active selection
- **THEN** the API MUST return HTTP 422 with `error_code: "selection.required"` and the frontend MUST resolve it to a localized message.
