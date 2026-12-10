## Purpose

Gives every API failure a stable, machine-readable identifier so clients can localize and branch on errors without parsing prose, while keeping a human-readable developer fallback on the wire.

## ADDED Requirements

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
