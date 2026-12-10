## ADDED Requirements

### Requirement: Decoded Image Loader Verification on Asset Upload
`POST /api/assets/upload` SHALL verify the decoded libvips loader (`meta.format_name`) against the allowed raster formats (`jpegload_buffer`, `pngload_buffer`, `webpload_buffer`) rather than trusting only the client-supplied `Content-Type` header.

#### Scenario: Spoofed Content-Type with disallowed image loader is rejected
- **WHEN** a client uploads a GIF, SVG, or TIFF payload with a spoofed `Content-Type: image/png` header
- **THEN** the API MUST reject the upload with an unsupported format client error without persisting the asset.
