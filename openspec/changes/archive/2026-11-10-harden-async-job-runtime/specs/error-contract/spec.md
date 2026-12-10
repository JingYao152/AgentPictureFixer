## ADDED Requirements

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

#### Scenario: Pool exhaustion is localizable

- **WHEN** a request cannot acquire a database connection within the configured timeout
- **THEN** the response MUST carry `service.unavailable` with the acquire timeout in `params`
