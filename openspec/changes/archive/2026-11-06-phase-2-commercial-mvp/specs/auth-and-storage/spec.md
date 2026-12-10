## MODIFIED Requirements

### Requirement: User Authentication & Session Security
The system SHALL provide secure user authentication supporting password-based login, 6-digit email OTP (One-Time Password) verification, and OAuth2/OIDC SSO single sign-on. Session tokens SHALL be issued as HS256 signed JSON Web Tokens (JWT) stored in secure `httpOnly` cookies. Endpoints SHALL include:
- `POST /api/auth/send-code`: Send a 6-digit email verification code with 60s cooldown and Redis-backed TTL (300s).
- `POST /api/auth/register`: Register user with email, password, optional OTP verification, and optional display name.
- `POST /api/auth/login`: Authenticate with email and password.
- `POST /api/auth/login/otp`: Passwordless login using 6-digit email OTP (auto-registers if user does not exist).
- `POST /api/auth/password/reset`: Reset password using verified email OTP code.
- `POST /api/auth/logout`: Revoke session cookie.
- `GET /api/auth/me`: Retrieve current user profile.
- `PATCH /api/auth/me`: Update user display name or avatar URL.
- `GET /api/auth/sso/providers`: List enabled SSO providers (e.g., google, github, oidc).
- `GET /api/auth/sso/{provider}/authorize`: Generate OAuth2 authorization URL with Redis-backed CSRF state token.
- `GET /api/auth/sso/{provider}/callback`: Exchange OAuth2 authorization code, verify state, link or create user identity, issue session cookie, and redirect.

#### Scenario: User registration and token issuance
- **WHEN** a client submits a valid email, password, and valid verification code to `/api/auth/register`
- **THEN** the system MUST persist the user entity, issue an `access_token` httpOnly cookie, and return HTTP 200 with user profile.

#### Scenario: User authentication with credentials
- **WHEN** a client submits correct email and password to `/api/auth/login`
- **THEN** the system MUST verify the password hash, set the `access_token` cookie, and return HTTP 200 with user metadata.

#### Scenario: Email OTP generation and passwordless login
- **WHEN** a client requests an OTP via `/api/auth/send-code` and submits the code to `/api/auth/login/otp`
- **THEN** the system MUST verify the OTP against Redis, create the user if absent, set the `access_token` cookie, and return HTTP 200 with user profile.

#### Scenario: OAuth2 SSO callback and account automatic linking
- **WHEN** an external OAuth2 provider redirects to `/api/auth/sso/{provider}/callback` with valid `code` and `state`
- **THEN** the system MUST validate and consume the state, exchange the code for user info, link or create the `OAuthAccount` and `User`, set the session cookie, and issue HTTP 302 redirect to the frontend destination.

#### Scenario: Unauthorized access rejection
- **WHEN** a request without a valid session cookie attempts to access a protected endpoint
- **THEN** the system MUST return HTTP 401 Unauthorized with standard error details.

### Requirement: Edit Session Management Endpoints
The system SHALL provide REST endpoints for managing canvas edit sessions: `POST /api/sessions` to create a new session initialized with Revision 0, `GET /api/sessions` to list the user's sessions ordered by update time with preview metadata, `GET /api/sessions/{session_id}` to retrieve session state and current document snapshot, `PATCH /api/sessions/{session_id}` to update session title or commit updated `LayerDocument` snapshots into new Revisions, and `DELETE /api/sessions/{session_id}` to remove a session.

#### Scenario: Session creation with Revision 0
- **WHEN** an authenticated user sends `POST /api/sessions` with a title and optional source asset ID
- **THEN** the system MUST create an `EditSession`, create `Revision 0` holding a valid default `LayerDocument`, set `current_revision_id`, and return HTTP 201 with the session snapshot.

#### Scenario: Retrieve session details
- **WHEN** an authenticated user requests `GET /api/sessions/{session_id}` for an owned session
- **THEN** the system MUST return the session details including current revision number, action summary, and full `LayerDocument` JSON.

#### Scenario: Session document update and revision creation
- **WHEN** an authenticated user sends `PATCH /api/sessions/{session_id}` with an updated `LayerDocument` payload
- **THEN** the system MUST create a new incremental `Revision`, update `current_revision_id`, and return the updated session model.

#### Scenario: Session deletion
- **WHEN** an authenticated user sends `DELETE /api/sessions/{session_id}` for an owned session
- **THEN** the system MUST delete the session and cascade-delete associated revisions, returning HTTP 204 No Content.

## ADDED Requirements

### Requirement: Local Image Asset Upload
The system SHALL provide `POST /api/assets/upload` accepting `multipart/form-data` image uploads (`image/jpeg`, `image/png`, `image/webp` up to 20MB). It SHALL inspect image dimensions, color channels, alpha status, and compute a compact BlurHash string using `pyvips`, persist the binary via `StorageService`, and create an `Asset` entity associated with the current user.

#### Scenario: Upload valid JPEG image asset
- **WHEN** an authenticated user posts a valid JPEG image file (<20MB) to `/api/assets/upload`
- **THEN** the system MUST store the image, compute blurhash and dimensions, record the `Asset` entity, and return HTTP 201 with `AssetResponse`.

#### Scenario: Reject oversized or invalid MIME file
- **WHEN** a client attempts to upload an unsupported format or file exceeding 20MB
- **THEN** the system MUST reject the upload with HTTP 400 Bad Request without writing to object storage.
