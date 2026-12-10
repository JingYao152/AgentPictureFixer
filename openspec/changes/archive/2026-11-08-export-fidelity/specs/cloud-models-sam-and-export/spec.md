# cloud-models-sam-and-export Delta

## MODIFIED Requirements

### Requirement: High-Resolution Composite & Multi-Format Single Export
The system SHALL provide `POST /api/sessions/{session_id}/export` to render the active document into a flattened composite image in the requested format (PNG, JPEG, WebP) and resolution scale (1x, 2x, 4x), returning downloadable image bytes with appropriate media headers. The composite MUST reproduce the document as rendered on the canvas: every visible layer's position, scale, rotation, flip, opacity, crop, and all 11 color adjustments MUST be applied, and text layers MUST be rendered with their font, size, color, and position. The frontend `ExportModal` SHALL trigger this endpoint and initiate a browser file download of the synthesized binary blob.

#### Scenario: High-resolution PNG export at 2x scale
- **WHEN** a client posts an export request with format `png` and scale `2.0`
- **THEN** the system MUST render all visible layers, apply non-destructive adjustments, scale dimensions 2x, and stream the PNG binary with download headers.

#### Scenario: JPEG export with quality compression
- **WHEN** a client posts an export request with format `jpeg` and quality `85`
- **THEN** the system MUST flatten transparent layers against a white background, compress to JPEG at 85% quality, and return HTTP 200 with `image/jpeg`.

#### Scenario: Frontend single export download trigger
- **WHEN** a user initiates export from the frontend `ExportModal`
- **THEN** the client application MUST invoke `POST /api/sessions/{session_id}/export` and trigger a native file download of the received binary payload.

#### Scenario: Color adjustments are applied on export
- **WHEN** a layer has non-zero color adjustments and is exported
- **THEN** the exported pixels MUST reflect the same adjustments as the canvas within a defined tolerance.

#### Scenario: Transform fidelity
- **WHEN** a layer is rotated, flipped, or has opacity below 1.0
- **THEN** the exported composite MUST apply the same rotation, flip, and opacity.

#### Scenario: Text layer export
- **WHEN** the document contains a visible text layer
- **THEN** the exported composite MUST render the text with its configured font, size, color, and position.

### Requirement: Batch Packaging and Streaming ZIP Export
The system SHALL provide `POST /api/sessions/{session_id}/export-batch` accepting an array of asset IDs or revision numbers (up to 20 items), packaging them into a single compressed ZIP file, and streaming it directly to the client as `application/zip` with `Content-Disposition`. Every packaged image MUST be produced by the same fidelity path as single export. The frontend SHALL invoke this endpoint to download batch candidate assets as a unified archive.

#### Scenario: Export 4 candidate images in ZIP archive
- **WHEN** a client requests a batch export of 4 generated candidate assets
- **THEN** the system MUST package the 4 image files into a ZIP archive and stream it as `application/zip`.

#### Scenario: Limit batch count to maximum 20 items
- **WHEN** a client submits more than 20 asset IDs for batch export
- **THEN** the endpoint MUST reject the request with HTTP 400 Bad Request.

#### Scenario: Batch items use the same fidelity path
- **WHEN** a batch export includes composited revisions
- **THEN** each exported image MUST satisfy the same fidelity rules as a single export.
