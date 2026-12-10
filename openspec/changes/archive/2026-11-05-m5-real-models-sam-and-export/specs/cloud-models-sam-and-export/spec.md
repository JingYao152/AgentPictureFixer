## Purpose

Defines live generative vision model API integration, interactive SAM-2 point-click and freehand brush selection masking, and single/batch ZIP export delivery pipelines.

## ADDED Requirements

### Requirement: CloudAPIProvider Live Generative Model Integration
The system SHALL implement a `CloudAPIProvider` inheriting from `BaseVisionProvider` that interfaces with Codex Magpie / OpenAI-compatible vision model endpoints (`gpt-image-2`), converting prompts into high-resolution images and extracting BlurHash placeholders, with automatic fallback to `MockVisionProvider` when API keys are unconfigured or connections fail.

#### Scenario: Live image generation via cloud endpoint
- **WHEN** `generate_image` is invoked with valid prompt and `OPENAI_API_KEY` is configured
- **THEN** the provider MUST query the configured Codex Magpie endpoint, retrieve the generated image binary, and compute metadata and BlurHash.

#### Scenario: Fallback to mock on missing credentials or network failure
- **WHEN** `generate_image` is invoked without configured credentials or when the remote endpoint times out
- **THEN** the provider MUST gracefully fallback to `MockVisionProvider` synthesis without crashing or returning an unhandled 500 error.

### Requirement: Interactive Object Segmentation & Point-Click Selection
The system SHALL provide an interactive segmentation endpoint `POST /api/sessions/{session_id}/segment-point` receiving coordinate inputs `(x, y)` on a specified raster layer, computing a binary segmentation mask isolating the target object, saving it as an `Asset`, and returning the mask identifier.

#### Scenario: Point-click segmentation mask generation
- **WHEN** a user clicks on an object within an active raster layer
- **THEN** the endpoint MUST compute a binary alpha mask isolating the clicked object, persist it as a mask `Asset`, and return the mask asset UUID.

#### Scenario: Point out-of-bounds rejection
- **WHEN** click coordinates fall outside the bounds of the specified layer
- **THEN** the endpoint MUST return HTTP 400 Bad Request with out-of-bounds details.

### Requirement: Canvas Freehand Brush Selection Masking
The frontend SHALL provide a Konva `BrushMaskLayer` allowing users to paint, erase, and adjust brush stroke radius (1px to 100px) directly over the active layer, rendering a semi-transparent colored overlay with animated marching ants contour.

#### Scenario: Freehand brush mask painting
- **WHEN** the user selects the Brush tool and drags across the canvas
- **THEN** the `BrushMaskLayer` MUST render continuous stroke paths in real-time, accumulating the editable mask area.

#### Scenario: Clear or invert mask selection
- **WHEN** the user triggers the Clear Mask or Invert Mask command
- **THEN** the brush canvas MUST immediately clear all painted strokes or invert the binary mask alpha.

### Requirement: High-Resolution Composite & Multi-Format Single Export
The system SHALL provide `POST /api/sessions/{session_id}/export` to render the active document into a flattened composite image in the requested format (PNG, JPEG, WebP) and resolution scale (1x, 2x, 4x), returning downloadable image bytes with appropriate media headers.

#### Scenario: High-resolution PNG export at 2x scale
- **WHEN** a client posts an export request with format `png` and scale `2.0`
- **THEN** the system MUST render all visible layers, apply non-destructive adjustments, scale dimensions 2x, and stream the PNG binary with download headers.

#### Scenario: JPEG export with quality compression
- **WHEN** a client posts an export request with format `jpeg` and quality `85`
- **THEN** the system MUST flatten transparent layers against a white background, compress to JPEG at 85% quality, and return HTTP 200 with `image/jpeg`.

### Requirement: Batch Packaging and Streaming ZIP Export
The system SHALL provide `POST /api/sessions/{session_id}/export-batch` accepting an array of asset IDs or revision numbers (up to 20 items), packaging them into a single compressed ZIP file, and streaming it directly to the client as `application/zip` with `Content-Disposition`.

#### Scenario: Export 4 candidate images in ZIP archive
- **WHEN** a client requests a batch export of 4 generated candidate assets
- **THEN** the system MUST package the 4 image files into a ZIP archive and stream it as `application/zip`.

#### Scenario: Limit batch count to maximum 20 items
- **WHEN** a client submits more than 20 asset IDs for batch export
- **THEN** the endpoint MUST reject the request with HTTP 400 Bad Request.
