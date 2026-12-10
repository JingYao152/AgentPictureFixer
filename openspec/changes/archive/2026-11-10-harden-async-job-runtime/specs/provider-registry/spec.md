## ADDED Requirements

### Requirement: Retryable provider failures use bounded backoff

Provider calls that fail with a retryable condition (rate limiting, timeout, or a transient upstream error) SHALL be retried with exponential backoff and jitter under a configured maximum attempt count. A rate-limited response MUST NOT be retried immediately. Non-retryable failures (invalid credentials, invalid request, unsupported task) MUST fail without retrying the same provider.

#### Scenario: Rate limit uses backoff

- **WHEN** a provider returns HTTP 429
- **THEN** the next attempt MUST wait for a backoff interval with jitter and MUST NOT be issued immediately

#### Scenario: Retry budget is bounded

- **WHEN** a provider keeps failing with retryable errors
- **THEN** the system MUST stop after the configured attempt limit and fail the task with a stable error

#### Scenario: Non-retryable failure does not retry

- **WHEN** a provider rejects a request because of invalid credentials or an unsupported task
- **THEN** the system MUST NOT retry that provider and MUST continue to the next eligible provider or fail

### Requirement: Provider and user concurrency are bounded

The system SHALL enforce a configurable concurrency limit per provider and per user, and SHALL bound the number of queued runs per user. A user at the queue limit MUST be rejected with a stable, localizable error rather than allowing unbounded queue growth.

#### Scenario: Per-provider concurrency cap

- **WHEN** more concurrent calls target one provider than its configured limit
- **THEN** excess calls MUST wait or be rejected without exceeding the upstream limit

#### Scenario: Per-user queue cap

- **WHEN** a user already has the maximum allowed queued runs
- **THEN** a new asynchronous request MUST be rejected with a stable quota error and MUST NOT create a run
