## ADDED Requirements

### Requirement: Opt-In Demo Account Sign-In
The system SHALL support an opt-in one-click demo login controlled by the server configuration flag `DEMO_LOGIN_ENABLED` (default `false`).
- `GET /api/auth/demo/status` SHALL return whether demo sign-in is enabled (`{"enabled": boolean}`) without requiring authentication.
- `POST /api/auth/demo/login` SHALL, when `DEMO_LOGIN_ENABLED=true`, idempotently ensure the configured demo user exists, issue a standard `access_token` `httpOnly` JWT cookie, and return HTTP 200 with the user profile.
- When `DEMO_LOGIN_ENABLED=false`, `POST /api/auth/demo/login` MUST reject the request with HTTP 403 and MUST NOT create a demo user or issue a session cookie.
- The authentication page SHALL render the one-click demo button only when `GET /api/auth/demo/status` reports `enabled: true`.

#### Scenario: Demo login disabled by default
- **WHEN** `DEMO_LOGIN_ENABLED` is `false` (default) and a client requests `GET /api/auth/demo/status`
- **THEN** the system MUST return `{"enabled": false}`
- **AND** `POST /api/auth/demo/login` MUST return HTTP 403 without setting a session cookie

#### Scenario: One-click demo login when explicitly enabled
- **WHEN** `DEMO_LOGIN_ENABLED` is `true` and a client posts to `POST /api/auth/demo/login`
- **THEN** the system MUST ensure the configured demo account exists, set the `access_token` `httpOnly` cookie, and return HTTP 200 with the demo user profile
