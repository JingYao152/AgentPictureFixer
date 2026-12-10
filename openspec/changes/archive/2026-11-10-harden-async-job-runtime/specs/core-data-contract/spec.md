## ADDED Requirements

### Requirement: Database connections are not held across streams or external calls

A request-scoped database session SHALL NOT remain checked out for the lifetime of a streaming response or an external service call. The SSE endpoint MUST query its snapshot with a short-lived session and MUST release it before streaming. Endpoints that call an LLM, a vision provider, or a renderer SHALL commit or close their transaction before the external call and MUST use a fresh transaction for subsequent writes. Synchronous CPU-bound work invoked from an async request or worker SHALL run off the event loop.

#### Scenario: Many idle SSE connections do not exhaust the pool

- **WHEN** more concurrent editor tabs are connected to SSE than the configured pool size
- **THEN** other database-backed requests MUST continue to succeed and MUST NOT wait for SSE streams to end

#### Scenario: Slow LLM planning does not hold a connection

- **WHEN** a plan request spends several seconds in the planning model call
- **THEN** the database connection used to load the session MUST be released before the call

#### Scenario: Export rendering does not block other requests

- **WHEN** a large export is being rendered
- **THEN** the connection pool MUST remain available to other requests while rendering proceeds

#### Scenario: CPU work does not freeze the event loop

- **WHEN** an async request or worker performs image decoding or another CPU-heavy operation
- **THEN** that operation MUST run in a worker thread and heartbeats and other requests MUST continue to be served

### Requirement: Connection pool limits are explicit and observable

The database engine SHALL configure an explicit pool size, maximum overflow, and acquire timeout appropriate for the deployment. When the pool is exhausted, requests MUST fail promptly with a stable service-unavailable error rather than waiting indefinitely.

#### Scenario: Pool configuration is explicit

- **WHEN** the application starts
- **THEN** the engine MUST use configured pool size, overflow, and timeout values rather than library defaults

#### Scenario: Exhaustion fails fast

- **WHEN** every pooled connection is busy beyond the acquire timeout
- **THEN** the request MUST fail with a stable service-unavailable error within the configured timeout
