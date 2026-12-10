# cloud-models-sam-and-export Specification

## Purpose

Defines live generative vision model API integration, interactive SAM-2 point-click and freehand brush selection masking, and single/batch ZIP export delivery pipelines.

## Requirements

### Requirement: CloudAPIProvider Live Generative Model Integration
The system SHALL implement a `CloudAPIProvider` inheriting from `BaseVisionProvider` that interfaces with Codex Magpie / OpenAI-compatible vision model endpoints (`gpt-image-2`), converting prompts into high-resolution images and extracting BlurHash placeholders, with automatic fallback to `MockVisionProvider` when API keys are unconfigured or connections fail.

#### Scenario: Live image generation via cloud endpoint
- **WHEN** `generate_image` is invoked with valid prompt and `OPENAI_API_KEY` is configured
- **THEN** the provider MUST query the configured Codex Magpie endpoint, retrieve the generated image binary, and compute metadata and BlurHash.

#### Scenario: Fallback to mock on missing credentials or network failure
- **WHEN** `generate_image` is invoked without configured credentials or when the remote endpoint times out
- **THEN** the provider MUST gracefully fallback to `MockVisionProvider` synthesis without crashing or returning an unhandled 500 error.

### Requirement: Interactive Object Segmentation & Point-Click Selection
The system SHALL provide an interactive segmentation endpoint `POST /api/sessions/{session_id}/segment-point` receiving one or more positive and negative point coordinates on a specified raster layer, computing a binary segmentation mask isolating the target object through a real segmentation model, saving it as an `Asset`, and returning the mask identifier. The endpoint SHALL reject coordinates outside the layer bounds and SHALL NOT synthesize a geometric placeholder when a real segmentation provider is available.

#### Scenario: Point-click segmentation mask generation
- **WHEN** a user clicks on an object within an active raster layer
- **THEN** the endpoint MUST compute a binary alpha mask isolating the clicked object using the configured segmentation model, persist it as a mask `Asset`, and return the mask asset UUID.

#### Scenario: Multi-point refinement
- **WHEN** a user adds a negative point to exclude a region from the current selection
- **THEN** the endpoint MUST recompute the mask using all positive and negative points and return the refined mask.

#### Scenario: Point out-of-bounds rejection
- **WHEN** click coordinates fall outside the bounds of the specified layer
- **THEN** the endpoint MUST return HTTP 400 Bad Request with out-of-bounds details.

#### Scenario: Segmentation provider unavailable
- **WHEN** no real segmentation provider is configured or the provider call fails
- **THEN** the endpoint MUST return a stable error response and MUST NOT return a geometric placeholder mask.

### Requirement: Prompt-guided region selection
The system SHALL support `select_region_by_prompt` as an asynchronous tool that computes a selection mask from a text prompt using a real segmentation model, persists the mask as an `Asset`, and commits it as the active selection for the session's current revision. The tool MUST NOT create a document revision and MUST NOT synthesize a geometric placeholder when a real segmentation provider is available.

When the selected segmentation provider accepts prompt-guided segmentation, the tool SHALL pass the prompt to that provider. When the selected provider is point-only, the tool SHALL first localize the described target on the source image using the configured vision-language model and convert the resulting bounding box into positive points for that provider. If the model cannot localize the target, the tool MUST fail with the stable `selection.grounding_failed` error and MUST NOT commit an empty mask.

#### Scenario: Prompt-guided mask is committed
- **WHEN** a user or Agent runs `select_region_by_prompt` with a prompt and no explicit mask
- **THEN** the system MUST compute the mask, persist it, and make it the active selection for the current revision.

#### Scenario: Selection is consumed by a downstream tool
- **WHEN** a downstream tool runs without an explicit mask after prompt-guided selection
- **THEN** it MUST use the committed selection mask.

#### Scenario: Point-only provider is grounded first
- **WHEN** the selected segmentation provider supports points but not text prompts
- **THEN** the tool MUST obtain the target bounding box from the vision-language model, convert it to positive points, and pass those points to the provider.

#### Scenario: Grounding cannot find the target
- **WHEN** the vision-language model cannot produce a bounding box for the described target
- **THEN** the tool MUST fail with `selection.grounding_failed` and MUST NOT commit a mask or report success.

#### Scenario: Segmentation unavailable
- **WHEN** no real segmentation provider is configured or the provider fails
- **THEN** the tool MUST fail or disclose the mock fallback and MUST NOT present the placeholder as a real selection.

### Requirement: OCR text layers preserve source style cues

Text layers created from OCR boxes SHALL carry style attributes derived from the source region rather than fixed defaults. The system SHALL sample the dominant text color from pixels inside the box, SHALL derive the font size from the box height within the existing `[1, 1000]` bounds, and SHALL keep the box position as the layer's canvas position. When the exact source font cannot be identified, the system SHALL use a documented fallback font family and MUST still preserve the sampled color and estimated size.

#### Scenario: Colored title keeps its color

- **WHEN** OCR creates a text layer for a gold title on a dark background
- **THEN** the text layer's `font_color` MUST approximate the sampled gold color rather than defaulting to white.

#### Scenario: Font size follows the box height

- **WHEN** OCR creates a text layer from a box whose height is much larger than the default font size
- **THEN** the text layer's `font_size` MUST scale with the box height and MUST remain within the schema bounds.

#### Scenario: Fallback font is explicit

- **WHEN** the source font cannot be identified
- **THEN** the text layer MUST use the documented fallback font family and the export MUST render it with the preserved color and size.

### Requirement: Canvas Freehand Brush Selection Masking
The frontend SHALL provide a Konva `BrushMaskLayer` mounted in the active canvas, allowing users to paint, erase, and adjust brush stroke radius (1px to 100px) directly over the active layer, rendering a semi-transparent colored overlay with animated marching ants contour. The brush tool SHALL be selectable from the floating Toolbox, and the painted mask SHALL be usable as the selection for downstream Agent operations.

#### Scenario: Freehand brush mask painting
- **WHEN** the user selects the Brush tool and drags across the canvas
- **THEN** the `BrushMaskLayer` MUST render continuous stroke paths in real-time, accumulating the editable mask area.

#### Scenario: Clear or invert mask selection
- **WHEN** the user triggers the Clear Mask or Invert Mask command
- **THEN** the brush canvas MUST immediately clear all painted strokes or invert the binary mask alpha.

#### Scenario: Brush tool is reachable
- **WHEN** the editor loads
- **THEN** the Brush tool MUST be present in the Toolbox and activating it MUST mount the brush overlay on the canvas.

#### Scenario: Brush radius adjustment
- **WHEN** the user changes the brush radius
- **THEN** subsequent strokes MUST use the new radius while existing strokes remain unchanged.

### Requirement: High-Resolution Composite & Multi-Format Single Export

The system SHALL provide `POST /api/sessions/{session_id}/export` to render the active document into `png`, `jpeg`, `webp`, or layered `psd` at 1x/2x/4x scale, loading layer assets via one `IN (...)` query and bounded concurrent storage reads (`Semaphore(8)`) outside DB transactions. Non-upscaled exports return binary bytes directly, while `ai_upscale` (`2x` | `4x`) requests validate pixel limits (`422`) and enqueue an ARQ async job returning HTTP `202 Accepted`.

#### Scenario: High-resolution PNG export at 2x scale

- **WHEN** a client posts an export request with format `png` and scale `2.0` (with `ai_upscale="none"`)
- **THEN** the system MUST batch-load layer assets via `IN (...)` + `Semaphore(8)` outside DB transactions, render all visible layers with adjustments at 2x scale, and stream the PNG binary with download headers.

#### Scenario: JPEG export with quality compression

- **WHEN** a client posts an export request with format `jpeg` and quality `85`
- **THEN** the system MUST flatten transparent layers against a white background, compress to JPEG at 85% quality, and return HTTP 200 with `image/jpeg`.

#### Scenario: Layered PSD export preserves multi-layer structure

- **WHEN** a client posts an export request with format `psd` on a document containing a background layer, a subject layer, and a text layer
- **THEN** the system MUST return HTTP 200 with `image/vnd.adobe.photoshop` and a valid `.psd` binary containing all three named layers with matching visibility and opacity.

#### Scenario: Frontend single export download trigger

- **WHEN** a user initiates export from the frontend `ExportModal`
- **THEN** the client application MUST invoke `POST /api/sessions/{session_id}/export` and trigger a native file download of the received binary payload (or download from the completed async job when `202` is returned).

#### Scenario: Color adjustments are applied on export

- **WHEN** a layer has non-zero color adjustments and is exported
- **THEN** the exported pixels MUST reflect the same adjustments as the canvas with mean absolute RGB delta `<= 2/255` (max per-channel error `<= 4/255`).

#### Scenario: Transform fidelity

- **WHEN** a layer is rotated, flipped, or has opacity below 1.0
- **THEN** the exported composite MUST apply the same rotation, flip, and opacity.

#### Scenario: Text layer export

- **WHEN** the document contains a visible text layer
- **THEN** the exported composite MUST render the text with its configured font, size, color, and position.

#### Scenario: AI-upscaled export runs asynchronously via ARQ

- **WHEN** a client posts an export request with `ai_upscale="2x"` or `"4x"` within pixel limits
- **THEN** the API MUST validate pixel budgets upfront, enqueue `execute_export_composite_job` on ARQ, and return HTTP `202 Accepted` with `job_id` and `poll_url` without blocking an API worker.

### Requirement: Batch Packaging and Streaming ZIP Export

`POST /api/sessions/{session_id}/export-batch` (up to 20 items) SHALL validate inputs in a short DB transaction and enqueue an ARQ async job returning HTTP `202 Accepted` instead of blocking the event loop. Both session batch exports and `GET /api/batch-jobs/{batch_id}/export-zip` SHALL batch-load `Asset` rows via `IN (...)`, fetch bytes with `Semaphore(8)` outside DB transactions, package with `ZIP_STORED` or `zipstream-ng`, include `manifest.json`, and expose `X-Batch-Failed-Count`.

#### Scenario: Export 4 candidate images in ZIP archive

- **WHEN** a client requests a batch export of 4 generated candidate assets
- **THEN** the API MUST enqueue the ARQ batch export job (`202 Accepted`) and the worker MUST package the 4 image files using `ZIP_STORED` (or streaming ZIP) plus `manifest.json` downloadable as `application/zip`.

#### Scenario: Limit batch count to maximum 20 items

- **WHEN** a client submits more than 20 asset IDs for batch export
- **THEN** the endpoint MUST reject the request with HTTP 400 Bad Request before enqueueing any job.

#### Scenario: Batch items use the same fidelity path

- **WHEN** a batch export includes composited revisions
- **THEN** each exported image MUST satisfy the same fidelity rules as a single export.

#### Scenario: Partial failure is reported, not hidden

- **WHEN** one requested item cannot be rendered but others succeed
- **THEN** the ZIP MUST contain the successful items and a manifest entry identifying the failed item and its reason
- **AND** the download response MUST carry `X-Batch-Failed-Count` matching the manifest
- **AND** the client MUST show a partial-failure notice.

#### Scenario: Total failure returns no archive

- **WHEN** every requested item fails to render
- **THEN** the export job MUST fail with a stable localizable error and MUST NOT produce an empty or misleading ZIP.

### Requirement: Generation provenance is visible
The system SHALL distinguish cloud-generated results from mock fallback results in the editor without exposing credentials. Cloud results SHALL identify the provider and model that produced them.

#### Scenario: Cloud generation succeeds
- **WHEN** a configured cloud provider produces candidates
- **THEN** the editor MUST identify the results as cloud-generated and display the provider and model name.

#### Scenario: Mock fallback occurs
- **WHEN** credentials are absent or every configured provider fails and mock fallback is used
- **THEN** the editor MUST disclose that the results are simulated and communicate the reason without exposing secrets.

### Requirement: Selection State Persistence and Agent Handoff

The system SHALL persist active selection state and history in Cache Redis using atomic Redis Lua scripts for `commit`, `undo`, `redo`, and `clear` so concurrent clicks or brush strokes cannot lose updates. Selection undo and redo SHALL operate without mutating the layer document, and mask-accepting Agent tools SHALL consume the active selection when no explicit mask is supplied.

#### Scenario: Selection survives refresh

- **WHEN** the user reloads the editor with an active selection
- **THEN** the selection overlay and its mask MUST be restored for the current revision.

#### Scenario: Selection undo and redo

- **WHEN** the user undoes a brush stroke or a point-click selection
- **THEN** the Lua script MUST atomically restore the previous selection without changing any layer, adjustment, or document history entry.

#### Scenario: Agent consumes the active selection

- **WHEN** the user asks the Agent to erase or replace the selected region without providing a mask
- **THEN** the dispatched tool run MUST use the active selection mask.

#### Scenario: Selection bound to a revision

- **WHEN** the user switches to a different revision
- **THEN** the selection MUST resolve to that revision's stored selection, or be empty if none exists.

#### Scenario: Concurrent selection commits preserve atomic history integrity

- **WHEN** two selection `commit` operations execute concurrently for the same `(session_id, revision_id)`
- **THEN** the Redis Lua script MUST execute each read-modify-write atomically so neither history entry is lost and the TTL is refreshed atomically.

### Requirement: Tool-created text layers export
The composite exporter SHALL render text layers created or edited through the text tools with their configured content, font, size, color, opacity, and transform. Batch export revisions containing such text layers SHALL use the same fidelity path as single export.

#### Scenario: Single export includes tool-created text
- **WHEN** a document containing a tool-created text layer is exported
- **THEN** the composite MUST render the text with its configured content, font, size, color, opacity, and transform.

#### Scenario: Batch export includes text layers
- **WHEN** a batch export includes revisions containing tool-created text layers
- **THEN** every packaged image MUST satisfy the same text rendering fidelity rules as single export.

### Requirement: Export quality and progress are honored

The export endpoint SHALL apply the requested compression quality for formats that support it. The frontend SHALL keep the export modal or an equivalent progress surface visible until the download completes, SHALL show progress or an indeterminate busy state during rendering, and SHALL report failure without silently closing.

#### Scenario: JPEG quality affects output

- **WHEN** a client exports JPEG with quality 85
- **THEN** the encoder MUST use quality 85 rather than a fixed default

#### Scenario: Export shows progress

- **WHEN** the user starts a 4x export
- **THEN** the interface MUST show an in-progress state until the file is ready or the request fails

#### Scenario: Export failure is visible

- **WHEN** the export request fails
- **THEN** the interface MUST show a localizable error and MUST NOT present the export as completed

### Requirement: Generated and mock results are visibly distinguished

The editor SHALL display whether generated candidates and selection results came from a real provider or from the mock fallback, including the provider and model when real, without exposing credentials. The distinction MUST be available wherever the result is consumed, not only in a transient message.

#### Scenario: Real generation shows provenance

- **WHEN** a configured cloud provider produces candidates
- **THEN** the candidate surface MUST show the provider and model that produced them

#### Scenario: Mock generation is labeled

- **WHEN** candidates are produced by the mock fallback
- **THEN** the candidate surface MUST label them as simulated and show the safe fallback reason

### Requirement: Bit-Depth-Safe Export

The document renderer SHALL normalize raster samples using the source image's actual sample format before applying color adjustments or compositing. Eight-bit integer, sixteen-bit integer, thirty-two-bit integer, and floating-point sources MUST map to the same 0..1 working range without clipping midtones. A sixteen-bit PNG upload MUST NOT render as pure white, and eight-bit behavior MUST remain unchanged.

#### Scenario: Sixteen-bit PNG preserves midtones
- **WHEN** a document contains a 16-bit PNG layer with a midtone value around 128/255 and is exported as PNG
- **THEN** the exported pixel MUST remain near that midtone value (within one 8-bit step) instead of clipping to 255.

#### Scenario: Eight-bit export is unchanged
- **WHEN** a document contains an ordinary 8-bit PNG layer
- **THEN** the exported pixels MUST match the existing fidelity behavior before this change.

#### Scenario: Adjustments use the normalized range
- **WHEN** a 16-bit source layer has a non-zero color adjustment
- **THEN** the adjustment MUST apply to the normalized pixel values and the result MUST remain in the valid output range.

#### Scenario: Alpha survives normalization
- **WHEN** a 16-bit PNG with an alpha channel is exported
- **THEN** the alpha channel MUST be normalized with the same source bit depth and MUST NOT become fully opaque or fully transparent.

### Requirement: SAM2-to-Brush Mask Refinement and Canvas Composite Rendering
When an active SAM2 `mask_asset_id` exists, `BrushMaskLayer` SHALL load `/api/assets/${mask_asset_id}` as its base bitmap, hide `CommittedSelectionOverlay` while `activeTool === "brush"` with `baseMaskUrl` present, and composite `baseMaskImage + strokes` on an offscreen canvas before inverting alpha when `inverted === true`. `POST /api/sessions/{session_id}/selection/refine` SHALL persist the refined mask onto `SelectionService` history.

#### Scenario: Erase stroke over a committed SAM2 mask is immediately visible
- **WHEN** a user has a committed SAM2 selection (`mask_asset_id`), switches to `activeTool === "brush"`, and erases an edge region in `BrushMaskLayer`
- **THEN** `CommittedSelectionOverlay` MUST be hidden, the base mask MUST load from `/api/assets/${mask_asset_id}`, and the erased region MUST disappear immediately on canvas and persist via `POST /api/sessions/{session_id}/selection/refine`.

#### Scenario: Inverted brush refinement inverts the full base-plus-strokes composite
- **WHEN** `BrushMaskLayer` has a loaded `baseMaskImage`, user paint/erase strokes, and `inverted === true`
- **THEN** `BrushMaskLayer` MUST composite `baseMaskImage` and all strokes onto the offscreen canvas first and invert the resulting composite alpha before display and PNG export.

#### Scenario: Brush radius remains controlled by ScrubberSlider
- **WHEN** the user refines a SAM2 mask in `SelectionToolbar`
- **THEN** `SelectionToolbar` MUST display the localized refinement mode indicator and adjust brush size via `ScrubberSlider` without introducing any raw `<input type="range">`.

### Requirement: Commercial Export Presets Router and Guarded AI Super-Resolution
`backend/app/api/export.py` SHALL expose `GET /api/export/presets` via a dedicated `export_presets_router = APIRouter(prefix="/export", ...)` registered in `api/__init__.py` and `main.py`. `POST /api/sessions/{session_id}/export` SHALL support platform presets and `ai_upscale` (`none` | `2x` | `4x`) guarded by pixel limits (`422`) and timeout (`504`). `ExportModal.tsx` and P0 `useEditorDocumentActions.ts` (`handleExportSingle`) SHALL wire these options with EN/ZH i18n and a11y.

#### Scenario: Fetch presets from dedicated router and export Amazon Main
- **WHEN** a client calls `GET /api/export/presets` and posts `{"preset_id": "amazon_main"}` to `POST /api/sessions/{session_id}/export`
- **THEN** `GET /api/export/presets` MUST return `200` with all 5 built-in presets (`amazon_main`, `taobao_main`, `xiaohongshu_3_4`, `xiaohongshu_1_1`, `shopify_hero`), and the export MUST return `200` `image/jpeg` at `2000×2000` flattened onto `#FFFFFF`.

#### Scenario: Synchronous AI upscale enforces pixel limits and timeout
- **WHEN** a client requests `ai_upscale="4x"` on an image exceeding `export_max_upscale_input_pixels` or `export_max_output_pixels`, or when `VisionTask.UPSCALE` exceeds `export_ai_upscale_timeout_seconds`
- **THEN** the API MUST reject oversized requests with `422` (`export.pixel_limit_exceeded`) before invoking pyvips/provider upscale and MUST return `504` (`export.upscale_timeout`) on timeout.

### Requirement: Tool #29 E-Commerce Hero Text Region Replacement
The system SHALL register tool #29 `replace_text_region` (`ASYNC_WORKER`, `category="text"`) and update `backend/tests/test_tool_registry.py` from `28` to `29`. The worker SHALL localize via `bbox`, `mask_asset_id`, or `provider.run_task(VisionTask.OCR, ...)` + `ocr_svc.extract_text_boxes` / `normalize_text_boxes`, sample colors via `sample_text_colors`, build masks via `text_mask_png`, inpaint, and insert an editable text layer; unmatched `target_text` MUST fail with `text.region_not_found`.

#### Scenario: Replace promotional headline on an e-commerce hero image
- **WHEN** a user or Agent invokes `replace_text_region` with `bbox=[120, 80, 420, 96]` (or a `target_text` matching an OCR box returned by `VisionTask.OCR`) and `replacement_text="50% OFF TODAY"` under `VISION_PROVIDER_MODE=mock`
- **THEN** the worker MUST erase the masked region via `VisionTask.INPAINT`, insert an editable `LayerNode(kind="text")` with `"50% OFF TODAY"`, and commit a new `Revision`.

#### Scenario: Unmatched target text returns text.region_not_found in live and mock modes
- **WHEN** `replace_text_region` is invoked with `target_text="NONEXISTENT"` and no `bbox` or `mask_asset_id` under `VISION_PROVIDER_MODE=mock`
- **THEN** OCR box matching MUST find no hit (with no fallback synthetic box) and the tool run MUST fail with `text.region_not_found` without committing a revision.

### Requirement: Commercial Export Dimension Pairing and Stretch Precision
Single export requests SHALL require `target_width` and `target_height` to be specified together, and stretch mode SHALL pad/embed before cropping to guarantee exact target dimensions.

#### Scenario: Partial target dimensions rejected
- **WHEN** `SingleExportRequest` provides `target_width` without `target_height` (or vice versa)
- **THEN** schema validation fails with a validation error.

### Requirement: Pre-Render Pixel Limit Enforcement and sRGB Export Normalization
Single and preset exports SHALL enforce `export_max_output_pixels` on both the pre-resize rendered pixel budget (`render_w * render_h`) and the final target pixel budget (`final_w * final_h`), and `_finalize_raster_export` SHALL normalize decoded raster buffers to 8-bit `srgb` before compositing or flattening.

#### Scenario: Large intermediate render before downscale is rejected
- **WHEN** a client exports a `4000×4000` canvas with `scale=4.0`, `ai_upscale="none"`, and `preset_id="taobao_main"` (`800×800`) whose intermediate `render_w * render_h` exceeds `export_max_output_pixels`
- **THEN** the endpoint MUST reject the request with HTTP `422` (`export.pixel_limit_exceeded`) before calling `render_document`.

#### Scenario: Non-sRGB or 16-bit upscaled output normalizes cleanly
- **WHEN** an external upscaler returns a 16-bit or grayscale PNG buffer to `_finalize_raster_export` with `fit_mode="contain"` or `format="jpeg"`
- **THEN** `_finalize_raster_export` MUST normalize the buffer to 8-bit `srgb` and produce valid output bytes without raising a libvips band/depth error.

### Requirement: Single-Scale OCR Coordinate Mapping in Text Replacement
When `replace_text_region` targets an existing raster layer (`target_layer is not None`), the worker SHALL map OCR bounding box coordinates and derived font size using the layer's `transform.scale_x`/`scale_y` directly without multiplying by `canvas_width / src_w` or `canvas_height / src_h`; canvas-ratio scaling SHALL apply only when `target_layer is None`.

#### Scenario: Replacing text on a raster layer smaller than the canvas preserves position and font size
- **WHEN** `replace_text_region` executes on a `600×400` raster layer placed at `(100, 50)` with `scale_x=1.0, scale_y=1.0` inside a `1200×800` canvas and OCR matches a box at `(40, 20, 120, 40)`
- **THEN** the created text layer MUST be positioned at `(140, 70)` with font size derived from height `40` (not doubled to `(180, 90)` and `80`).

### Requirement: Static and Offloaded SAM ONNX Decoder Model Delivery

`GET /api/sessions/segmentation/decoder-model` SHALL NOT read the ONNX binary into Python process memory via `read_bytes()`. When `SAM_DECODER_CDN_URL` is configured, it SHALL return HTTP `302 Found` to the static Nginx/CDN URL; locally it SHALL stream via `FileResponse` or `X-Accel-Redirect`.

#### Scenario: Production ONNX decoder request redirects to CDN or Nginx static asset

- **WHEN** `SAM_DECODER_CDN_URL` is configured and an authenticated client requests `GET /api/sessions/segmentation/decoder-model`
- **THEN** the API MUST return HTTP `302 Found` with `Location` pointing to the configured static/CDN URL without reading file bytes into Python memory.

#### Scenario: Local ONNX decoder request streams via FileResponse

- **WHEN** `SAM_DECODER_CDN_URL` is unset and a local decoder `.onnx` file exists
- **THEN** the API MUST stream the binary using `FileResponse` (or `X-Accel-Redirect`) with `application/octet-stream` and `Cache-Control` headers.
