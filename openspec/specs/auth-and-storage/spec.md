# auth-and-storage Specification

## Purpose

Defines user authentication via bcrypt and JWT httpOnly cookies, the multi-backend object storage service abstraction (`StorageService`), and REST API endpoints for session lifecycle management.

## Requirements

### Requirement: User Authentication & Session Security
The system SHALL provide secure user authentication supporting password-based login, 6-digit email OTP (One-Time Password) verification, and OAuth2 single sign-on. Session tokens SHALL be issued as HS256 signed JSON Web Tokens (JWT) stored in secure `httpOnly` cookies. Endpoints SHALL include:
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

### Requirement: Pluggable Object Storage Service (StorageService)
The system SHALL provide an asynchronous `StorageService` supporting local filesystem storage, local S3-compatible instances (MinIO/RustFS), and Cloudflare R2 / AWS S3. It SHALL generate presigned PUT URLs for direct client uploads and presigned GET URLs for asset viewing. For S3-compatible backends, `StorageService` SHALL manage a process-level long-lived `aioboto3` S3 client singleton via `AsyncExitStack`, exposing idempotent `startup()` and `shutdown()` lifecycle hooks (with lazy initialization fallback when `startup()` has not been called) and configuring `botocore.config.Config(max_pool_connections=100, retries={"max_attempts": 3, "mode": "adaptive"}, connect_timeout=5, read_timeout=30)`. `StorageService` SHALL expose `async def head_object(self, storage_key: str) -> dict[str, Any] | None` returning `{"content_length": int, "content_type": str}` when the object exists (via S3 `head_object` or local `aiofiles.os.stat`) and `None` when absent. In `local` storage mode, directory creation and file existence checks MUST use asynchronous `aiofiles.os.makedirs` and `aiofiles.os.path.isfile` rather than blocking `Path.mkdir` / `Path.is_file`. `StorageService` SHALL expose `ensure_production_storage_configured()` which MUST raise a `RuntimeError` if `env == "production"` and `storage_provider == "local"`.

#### Scenario: Presigned upload URL generation
- **WHEN** a client requests a presigned upload URL with asset metadata (content type, file size)
- **THEN** the system MUST return a time-limited presigned PUT URL and the assigned S3 storage key.

#### Scenario: Presigned download URL generation
- **WHEN** a client requests a download link for an asset
- **THEN** the system MUST generate a valid presigned GET URL or a locally routed URL that allows read access to the image binary.

#### Scenario: S3 client singleton is reused across concurrent storage operations
- **WHEN** `StorageService.startup()` is called in S3 mode and multiple presign, upload, download, and delete operations execute concurrently
- **THEN** all operations MUST reuse the same long-lived `aioboto3` S3 client instance configured with `max_pool_connections=100`, adaptive retries (`max_attempts=3`), `connect_timeout=5`, and `read_timeout=30`, and `shutdown()` MUST close the `AsyncExitStack` cleanly.

#### Scenario: Head object metadata inspection across S3 and local backends
- **WHEN** `head_object(storage_key)` is called for an existing or missing object in S3 or local mode
- **THEN** it MUST return `{"content_length": int, "content_type": str}` via S3 `head_object` or `aiofiles.os.stat` when present without downloading the object payload, and MUST return `None` when the key does not exist.

#### Scenario: Local storage avoids synchronous filesystem blocking
- **WHEN** `save_file_bytes`, `read_file_bytes`, or `delete_file` runs in `local` provider mode
- **THEN** directory creation and file existence checks MUST execute asynchronously via `aiofiles.os.makedirs` and `aiofiles.os.path.isfile` without blocking the asyncio event loop.

#### Scenario: Production guard rejects local filesystem storage
- **WHEN** `ensure_production_storage_configured()` is called with `env="production"` and `storage_provider="local"`
- **THEN** the system MUST raise a `RuntimeError` preventing single-node local storage from running in production.

### Requirement: Asset Image Processing and BlurHash Extraction
The storage and media pipeline SHALL provide image metadata extraction and BlurHash generation using `pyvips` and vectorized NumPy computation, calculating image width, height, alpha channel status, and a compact BlurHash string representation for progressive rendering. `compute_blurhash` SHALL use a precomputed 256-entry sRGB-to-linear lookup table and cached cosine basis matrices via NumPy tensor contraction so 32x32 thumbnail hashing completes in `< 1ms` and releases the Python GIL.

#### Scenario: Ingest image and compute BlurHash
- **WHEN** an image file (PNG/JPEG/WebP) is processed by `compute_blurhash`
- **THEN** the system MUST extract resolution metadata and compute a standard BlurHash string using the 256-entry sRGB LUT and cached NumPy cosine basis matrices without per-pixel Python loops, completing 32x32 thumbnail hashing in `< 1ms`.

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

### Requirement: Local Image Asset Upload
The system SHALL provide `POST /api/assets/upload` accepting `multipart/form-data` image uploads (`image/jpeg`, `image/png`, `image/webp` up to 20MB). It SHALL inspect image dimensions, color channels, alpha status, and compute a compact blurhash string using `pyvips`, persist the binary via `StorageService`, and create an `Asset` entity associated with the current user.

#### Scenario: Upload valid JPEG image asset
- **WHEN** an authenticated user posts a valid JPEG image file (<20MB) to `/api/assets/upload`
- **THEN** the system MUST store the image, compute blurhash and dimensions, record the `Asset` entity, and return HTTP 201 with `AssetResponse`.

#### Scenario: Reject oversized or invalid MIME file
- **WHEN** a client attempts to upload an unsupported format or file exceeding 20MB
- **THEN** the system MUST reject the upload with HTTP 400 Bad Request without writing to object storage.

### Requirement: Session document updates require a base revision
`PATCH /api/sessions/{session_id}` SHALL require `base_revision_id` whenever it carries a `LayerDocument` update. When the supplied base equals the session's current revision, the system MUST create the new revision and return the updated session. When it does not match, the system MUST return HTTP 409 with a stable revision-conflict error and MUST leave the session document unchanged. Title-only updates MAY omit `base_revision_id`.

#### Scenario: Matching base update succeeds
- **WHEN** a client sends a document update with the session's current revision as `base_revision_id`
- **THEN** the system MUST create a new revision and return the updated session snapshot

#### Scenario: Stale base update is rejected
- **WHEN** a client sends a document update whose `base_revision_id` is not the current revision
- **THEN** the system MUST return HTTP 409 with the current revision in structured error parameters and MUST NOT create a revision

#### Scenario: Title-only update is unaffected
- **WHEN** a client updates only the session title without a document payload
- **THEN** the update MUST succeed without requiring `base_revision_id`

### Requirement: Session asset access follows document references and ownership
The session asset endpoint SHALL serve the session's source asset, candidate assets, and any asset referenced by the session's current document. `collect_document_asset_ids` SHALL traverse `document.get("layers", [])` directly to extract `asset_id` and `mask_asset_id` UUIDs without invoking full `LayerDocument.model_validate` on raw JSONB dictionaries. Every asset read used by session access, single export, batch export, and worker input SHALL verify that the asset belongs to the session owner. An asset outside that set or owned by another user MUST be reported as not found.

#### Scenario: Worker-created layer asset is readable
- **WHEN** the current document references an asset created by a worker or plan step
- **THEN** the session asset endpoint MUST serve that asset to the session owner.

#### Scenario: Unreferenced asset is rejected
- **WHEN** a client requests a session asset that is neither the source, a candidate, nor referenced by the current document
- **THEN** the endpoint MUST return not found.

#### Scenario: Raw JSONB document extracts asset UUIDs without full Pydantic validation
- **WHEN** `collect_document_asset_ids` receives a raw `dict` representing a `LayerDocument` snapshot
- **THEN** it MUST extract all valid `asset_id` and `mask_asset_id` UUIDs by iterating `document.get("layers", [])` directly without calling `LayerDocument.model_validate`, safely ignoring missing or malformed entries.

#### Scenario: Cross-user asset is rejected
- **WHEN** a client requests or exports an asset owned by another user
- **THEN** the system MUST deny access and MUST NOT include the asset bytes.

### Requirement: Session Revision History and Revert Endpoints
The system SHALL expose `GET /api/sessions/{session_id}/revisions` to list a session's persisted revisions in descending revision order and `POST /api/sessions/{session_id}/revisions/{revision_id}/revert` to restore a prior revision's `LayerDocument` by appending a new forward revision via optimistic concurrency.

#### Scenario: List session revisions
- **WHEN** an authenticated session owner requests `GET /api/sessions/{session_id}/revisions`
- **THEN** the system MUST return `RevisionSummary` items ordered from newest to oldest, including `revision_number`, `parent_revision_id`, `action_summary`, and `created_at`.

#### Scenario: Revert to an earlier revision appends a forward revision
- **WHEN** an authenticated session owner posts to `POST /api/sessions/{session_id}/revisions/{revision_id}/revert` for a revision belonging to that session
- **THEN** the system MUST create a new revision whose `document` matches the target revision's `LayerDocument`, advance `current_revision_id`, and preserve all prior revision rows.

#### Scenario: Cross-session revision revert rejected
- **WHEN** a client attempts to revert to a `revision_id` belonging to a different session
- **THEN** the system MUST reject the request with `session.revision_missing` without modifying the session.

### Requirement: Layered PSD Session Import
The system SHALL provide `POST /api/sessions/import-psd` accepting `multipart/form-data` `.psd` uploads (up to 50MB). It SHALL parse canvas dimensions and individual layers (raster pixel layers stored as owned `Asset` records, and text layers mapped to `text` `LayerNode` entries preserving text content, font size, color, position, opacity, visibility, and blend mode), create an `EditSession` initialized with `Revision 0`, and return `SessionDetailResponse`. Unsupported or corrupt PSD files MUST be rejected with HTTP 400 without leaving orphaned assets.

#### Scenario: Import multi-layer PSD into a new editing session
- **WHEN** an authenticated user uploads a valid `.psd` file containing raster and text layers to `/api/sessions/import-psd`
- **THEN** the system MUST persist each raster layer as an `Asset`, create `Revision 0` with matching `LayerNode` entries in bottom-to-top order, and return HTTP 201 with `SessionDetailResponse`.

#### Scenario: Reject corrupt or oversized PSD upload
- **WHEN** a client uploads a non-PSD binary or a file exceeding 50MB to `/api/sessions/import-psd`
- **THEN** the system MUST return HTTP 400 with a stable upload error code and MUST NOT create a session or orphaned assets.

### Requirement: Personal Access Tokens for External Clients
The system SHALL provide `POST /api/auth/tokens`, `GET /api/auth/tokens`, and `DELETE /api/auth/tokens/{token_id}` allowing authenticated users to issue, list (prefix and metadata only), and revoke Personal Access Tokens (PATs). Tokens SHALL be stored as cryptographic hashes, returned in plaintext only once upon creation, and accepted via `Authorization: Bearer <token>` on API and MCP HTTP endpoints.

#### Scenario: Issue and authenticate with a Personal Access Token
- **WHEN** a user creates a PAT via `POST /api/auth/tokens` and sends `Authorization: Bearer <token>` to `GET /api/sessions`
- **THEN** the request MUST authenticate as that user, and revoking the token via `DELETE /api/auth/tokens/{token_id}` MUST immediately reject subsequent requests with HTTP 401.

### Requirement: Immutable Asset Binary Caching

Asset binaries SHALL be treated as immutable after upload because they are addressed by a generated asset id and never rewritten. Binary responses SHALL carry `Cache-Control: private, max-age=31536000, immutable` and a strong `ETag` derived from the stored bytes. Authorization SHALL still be enforced on every request, and a conditional request whose `If-None-Match` matches SHALL return 304 without reading or transferring the binary again.

#### Scenario: First read returns cache headers

- **WHEN** an authorized client requests an asset binary for the first time
- **THEN** the response MUST include the immutable `Cache-Control` directive and a strong `ETag`.

#### Scenario: Repeat read is validated cheaply

- **WHEN** the client repeats the request with the returned `ETag` in `If-None-Match`
- **THEN** the server MUST respond with 304 and MUST NOT retransmit the binary.

#### Scenario: Caching never bypasses ownership

- **WHEN** a client requests an asset owned by another user
- **THEN** the request MUST still be rejected regardless of cache headers or validators.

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

### Requirement: Decoded Image Loader Verification on Asset Upload
`POST /api/assets/upload` SHALL verify the decoded libvips loader (`meta.format_name`) against the allowed raster formats (`jpegload_buffer`, `pngload_buffer`, `webpload_buffer`) rather than trusting only the client-supplied `Content-Type` header, and SHALL persist the asset using the canonical MIME type and file extension derived from the decoded loader.

#### Scenario: Spoofed Content-Type with disallowed image loader is rejected
- **WHEN** a client uploads a GIF, SVG, or TIFF payload with a spoofed `Content-Type: image/png` header
- **THEN** the API MUST reject the upload with an unsupported format client error without persisting the asset.

#### Scenario: Mismatched allowed raster Content-Type is normalized to canonical decoded MIME and extension
- **WHEN** a client uploads valid JPEG bytes with a mismatched `Content-Type: image/png` header
- **THEN** the API MUST persist the asset with canonical `mime_type="image/jpeg"` and a `.jpg` storage key.

### Requirement: Bounded pyvips Runtime and Media Thread Pool
The media processing subsystem SHALL expose an idempotent `configure_pyvips_runtime()` function that bounds libvips resource usage to `cache_set_max(50)`, `cache_set_max_mem(128 * 1024 * 1024)`, `cache_set_max_files(20)`, and `concurrency_set(2)`, and SHALL provide a dedicated bounded `ThreadPoolExecutor` for offloading CPU-bound `pyvips` and PSD work from the asyncio event loop.

#### Scenario: pyvips runtime limits are applied idempotently
- **WHEN** `configure_pyvips_runtime()` is called during process startup or first media operation
- **THEN** libvips MUST be configured with max cache operations `50`, max cache memory `128 MiB`, max open files `20`, and concurrency `2`.

### Requirement: Zero-PNG PackBits RLE PSD Export
`export_psd` SHALL render each layer directly to an in-memory `pyvips` RGBA image (`render_layer_rgba_image`), compute non-transparent layer bounds via `pyvips` `find_trim()`, extract R/G/B/A NumPy planes directly from `write_to_memory()` without intermediate PNG encoding/decoding or Pillow full-frame copies, and encode PSD channel data using Photoshop-standard PackBits RLE compression (`Compression.rle`).

#### Scenario: Exported PackBits RLE PSD round-trips cleanly with >= 50% size reduction
- **WHEN** a multi-layer `LayerDocument` containing raster and text layers with transparent margins is exported via `export_psd`
- **THEN** no intermediate PNG encode/decode MUST occur per layer, the resulting PSD MUST use PackBits RLE channel compression reducing file size by `>= 50%` compared to raw uncompressed PSD output on transparent-margin layers, and parsing the exported bytes back via `parse_psd` / `psd-tools` MUST preserve layer names, visibility, text metadata, and pixel fidelity.
