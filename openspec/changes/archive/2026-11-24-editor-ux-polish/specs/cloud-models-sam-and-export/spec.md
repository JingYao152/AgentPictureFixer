# cloud-models-sam-and-export Delta

## MODIFIED Requirements

### Requirement: Batch Packaging and Streaming ZIP Export

The system SHALL provide `POST /api/sessions/{session_id}/export-batch` accepting an array of asset IDs or revision numbers (up to 20 items), packaging them into a single compressed ZIP file, and streaming it directly to the client as `application/zip` with `Content-Disposition`. Every packaged image MUST be produced by the same fidelity path as single export. The archive MUST include a machine-readable manifest listing every requested item that could not be rendered, with its identifier and a stable reason, and the endpoint MUST NOT silently omit an item. The response SHALL also expose the number of failed items through an `X-Batch-Failed-Count` header so the client can report partial failure without parsing the archive. When at least one item is packaged the response remains a 200 ZIP; when every requested item fails, the request MUST fail with a stable localizable error and MUST NOT return an archive. The frontend SHALL invoke this endpoint to download batch candidate assets as a unified archive and SHALL surface a partial-failure notice from the response header.

#### Scenario: Export 4 candidate images in ZIP archive

- **WHEN** a client requests a batch export of 4 generated candidate assets
- **THEN** the system MUST package the 4 image files into a ZIP archive and stream it as `application/zip`.

#### Scenario: Limit batch count to maximum 20 items

- **WHEN** a client submits more than 20 asset IDs for batch export
- **THEN** the endpoint MUST reject the request with HTTP 400 Bad Request.

#### Scenario: Batch items use the same fidelity path

- **WHEN** a batch export includes composited revisions
- **THEN** each exported image MUST satisfy the same fidelity rules as a single export.

#### Scenario: Partial failure is reported, not hidden

- **WHEN** one requested item cannot be rendered but others succeed
- **THEN** the ZIP MUST contain the successful items and a manifest entry identifying the failed item and its reason
- **AND** the response MUST carry `X-Batch-Failed-Count` matching the manifest
- **AND** the client MUST show a partial-failure notice.

#### Scenario: Total failure returns no archive

- **WHEN** every requested item fails to render
- **THEN** the request MUST fail with a stable localizable error and MUST NOT return an empty or misleading ZIP.
