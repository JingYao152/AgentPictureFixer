## Purpose

Defines user authentication via bcrypt and JWT httpOnly cookies, the multi-backend object storage service abstraction (`StorageService`), and REST API endpoints for session lifecycle management.

## ADDED Requirements

### Requirement: User Authentication & Session Security
The system SHALL provide secure user authentication with password hashing using bcrypt and session tokens using HS256 signed JSON Web Tokens (JWT) stored in `httpOnly` cookies. Endpoints SHALL include user registration (`POST /api/auth/register`), login (`POST /api/auth/login`), logout (`POST /api/auth/logout`), and identity retrieval (`GET /api/auth/me`).

#### Scenario: User registration and token issuance
- **WHEN** a client submits a valid email and strong password to `/api/auth/register`
- **THEN** the system MUST hash the password with bcrypt, persist the user entity, issue an `access_token` httpOnly cookie, and return the user profile.

#### Scenario: User authentication with credentials
- **WHEN** a client submits correct email and password to `/api/auth/login`
- **THEN** the system MUST verify the password hash, set the `access_token` cookie, and return HTTP 200 with user metadata.

#### Scenario: Unauthorized access rejection
- **WHEN** a request without a valid session cookie attempts to access a protected endpoint
- **THEN** the system MUST return HTTP 401 Unauthorized with standard error details.

### Requirement: Pluggable Object Storage Service (StorageService)
The system SHALL provide an asynchronous `StorageService` supporting local filesystem storage, local S3-compatible instances (MinIO/RustFS), and Cloudflare R2 / AWS S3. It SHALL generate presigned PUT URLs for direct client uploads and presigned GET URLs for asset viewing.

#### Scenario: Presigned upload URL generation
- **WHEN** a client requests a presigned upload URL with asset metadata (content type, file size)
- **THEN** the system MUST return a time-limited presigned PUT URL and the assigned S3 storage key.

#### Scenario: Presigned download URL generation
- **WHEN** a client requests a download link for an asset
- **THEN** the system MUST generate a valid presigned GET URL or a locally routed URL that allows read access to the image binary.

### Requirement: Asset Image Processing and BlurHash Extraction
The storage service SHALL provide image metadata extraction and blurhash generation using `pyvips`, calculating image width, height, alpha channel status, and a compact BlurHash string representation for progressive rendering.

#### Scenario: Ingest image and compute BlurHash
- **WHEN** an image file (PNG/JPEG/WebP) is processed by the storage pipeline
- **THEN** the system MUST extract resolution metadata and produce an 8x8 or 4x4 component BlurHash string matching BlurHash standard.

### Requirement: Edit Session Management Endpoints
The system SHALL provide REST endpoints for managing canvas edit sessions: `POST /api/sessions` to create a new session initialized with Revision 0 holding a base `LayerDocument`, `GET /api/sessions` to list the user's sessions ordered by update time, and `GET /api/sessions/{session_id}` to retrieve session state and current document snapshot.

#### Scenario: Session creation with Revision 0
- **WHEN** an authenticated user sends `POST /api/sessions` with a title and optional source asset ID
- **THEN** the system MUST create an `EditSession`, create `Revision 0` holding a valid default `LayerDocument`, set `current_revision_id`, and return HTTP 201 with the session snapshot.

#### Scenario: Retrieve session details
- **WHEN** an authenticated user requests `GET /api/sessions/{session_id}` for an owned session
- **THEN** the system MUST return the session details including current revision number, action summary, and full `LayerDocument` JSON.
