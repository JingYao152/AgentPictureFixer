# auth-and-storage Specification — Delta

## ADDED Requirements

### Requirement: Layered PSD Session Import
The system SHALL provide `POST /api/sessions/import-psd` accepting `multipart/form-data` `.psd` uploads (up to 50MB). It SHALL parse canvas dimensions and individual layers (raster pixel layers stored as owned `Asset` records, and text layers mapped to `text` `LayerNode` entries preserving text content, font size, color, position, opacity, visibility, and blend mode), create an `EditSession` initialized with `Revision 0`, and return `SessionDetailResponse`. Unsupported or corrupt PSD files MUST be rejected with HTTP 400 without leaving orphaned assets.

#### Scenario: Import multi-layer PSD into a new editing session
- **WHEN** an authenticated user uploads a valid `.psd` file containing raster and text layers to `/api/sessions/import-psd`
- **THEN** the system MUST persist each raster layer as an `Asset`, create `Revision 0` with matching `LayerNode` entries in bottom-to-top order, and return HTTP 201 with `SessionDetailResponse`.

#### Scenario: Reject corrupt or oversized PSD upload
- **WHEN** a client uploads a non-PSD binary or a file exceeding 50MB to `/api/sessions/import-psd`
- **THEN** the system MUST return HTTP 400 with a stable upload error code and MUST NOT create a session or orphaned assets.
