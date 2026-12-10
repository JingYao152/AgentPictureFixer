## MODIFIED Requirements

### Requirement: Decoded Image Loader Verification on Asset Upload
`POST /api/assets/upload` SHALL verify the decoded libvips loader (`meta.format_name`) against the allowed raster formats (`jpegload_buffer`, `pngload_buffer`, `webpload_buffer`) rather than trusting only the client-supplied `Content-Type` header, and SHALL persist the asset using the canonical MIME type and file extension derived from the decoded loader.

#### Scenario: Spoofed Content-Type with disallowed image loader is rejected
- **WHEN** a client uploads a GIF, SVG, or TIFF payload with a spoofed `Content-Type: image/png` header
- **THEN** the API MUST reject the upload with an unsupported format client error without persisting the asset.

#### Scenario: Mismatched allowed raster Content-Type is normalized to canonical decoded MIME and extension
- **WHEN** a client uploads valid JPEG bytes with a mismatched `Content-Type: image/png` header
- **THEN** the API MUST persist the asset with canonical `mime_type="image/jpeg"` and a `.jpg` storage key.
