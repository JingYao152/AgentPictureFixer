# async-pipeline-and-provider Delta

## MODIFIED Requirements

### Requirement: BaseVisionProvider Contract & MockVisionProvider Pipeline
The system SHALL define an abstract asynchronous `BaseVisionProvider` interface specifying visual AI operations (`generate_image`, `remove_background`, `segment`, `decompose_layers`, `ocr`, `inpaint`, `relight`, `upscale`). Each provider SHALL declare the set of operations it can serve. A provider that declares an operation MUST execute it against a real upstream service; a provider MUST NOT silently delegate a declared operation to the mock implementation. The system SHALL retain a `MockVisionProvider` using `pyvips` that synthesizes resolution-accurate images, transparent alpha cutouts, grid coordinate markings, timestamps, and valid BlurHash strings in memory without invoking external paid APIs, and the mock SHALL be used only when explicitly selected for development or when every real provider for the requested operation fails. The mock OCR operation SHALL return an empty text-box list and MUST NOT fabricate text.

#### Scenario: Mock text-to-image synthesis
- **WHEN** `generate_image` is called with prompt text, aspect ratio, and count in mock mode
- **THEN** `MockVisionProvider` MUST generate the requested number of high-quality image binaries with gradient fills and watermark text, along with matching image metadata and valid BlurHash strings.

#### Scenario: Mock background removal with alpha cutout
- **WHEN** `remove_background` is called with an image asset in mock mode
- **THEN** `MockVisionProvider` MUST return an RGBA PNG with an elliptical center alpha cutout preserving foreground subject pixels and clearing background pixels to transparent zero.

#### Scenario: Mock OCR does not fabricate text
- **WHEN** `ocr` is called in mock mode
- **THEN** `MockVisionProvider` MUST return an empty text-box list and MUST NOT invent text or coordinates.

#### Scenario: Declared operation executes against a real upstream
- **WHEN** a provider declares `remove_background` and is selected for that task
- **THEN** it MUST call its upstream service and MUST NOT return a mock-synthesized result.

#### Scenario: Mock is an explicit fallback
- **WHEN** every real provider for a task fails or no real provider is configured
- **THEN** the system MUST use the mock provider and report a safe fallback reason.

## ADDED Requirements

### Requirement: OCR task contract

The system SHALL expose an `ocr` visual task that accepts encoded image bytes and returns a normalized, ordered list of detected text boxes. Each text box SHALL carry non-empty `text`, integer `x`, `y`, `width`, and `height` values in source-image pixel coordinates, and an optional `confidence` in the range 0 to 1. The system SHALL discard boxes whose text is empty or whitespace, whose width or height is 2 pixels or less, or whose reported confidence is below 0.5. A box without a reported confidence MUST be kept. The system SHALL return coordinates at the source image resolution and MUST NOT resize or crop the analyzed image. A provider that declares `ocr` MUST execute the task against its upstream and MUST NOT fabricate text.

#### Scenario: Text boxes are returned at source resolution

- **WHEN** OCR is requested for an image of a given width and height
- **THEN** every returned box MUST lie within those dimensions and use those pixel coordinates.

#### Scenario: Empty and degenerate boxes are discarded

- **WHEN** an upstream returns a box with whitespace text or a width or height of 2 pixels or less
- **THEN** the system MUST remove that box from the result.

#### Scenario: Low-confidence boxes are discarded

- **WHEN** an upstream returns a box with a confidence below 0.5
- **THEN** the system MUST remove that box
- **AND** a box with no confidence field MUST be kept.

#### Scenario: OCR without a real provider

- **WHEN** the system runs in real-only mode and no configured provider declares `ocr`
- **THEN** the task MUST fail with a stable `ocr.provider_unavailable` error rather than return fabricated or mock text.

### Requirement: Optional text extraction during layer decomposition

`decompose_layers` SHALL accept an optional `include_text` flag that defaults to `false`. When `include_text` is `false`, decomposition SHALL preserve its current behavior and MUST NOT call OCR. When `include_text` is `true`, after producing the subject and background the system SHALL:

1. Run `ocr` against the decomposed source image.
2. Sort boxes top-to-bottom, then left-to-right, and map their coordinates from source-image pixels to canvas coordinates.
3. Remove the original text pixels: punch the text boxes out of the subject's alpha and inpaint the text region on the background using the existing `inpaint` task.
4. Insert one editable text layer per remaining box above the subject layer, with `kind="text"`, `role="text"`, the recognized `text_content`, the mapped `x`/`y` position, and a font size derived from the box height.
5. Record a stable `source_hash` on every text layer it creates.

If `ocr` resolves to the mock provider while `include_text` is `true`, the run MUST fail with the stable `ocr.provider_unavailable` error and MUST NOT silently return a decomposition without text layers. If a real OCR provider returns zero boxes, the run MUST succeed with zero text layers. Repeated extraction MUST replace only OCR-created text layers and MUST preserve user-created text layers.

#### Scenario: Text layers are created from recognized text

- **WHEN** decomposition runs with `include_text=true` on an image containing readable text
- **THEN** the new revision MUST contain one editable text layer per recognized box, positioned over the corresponding source region
- **AND** each text layer MUST carry the recognized text as its content.

#### Scenario: Original text is removed from raster layers

- **WHEN** text layers are created during decomposition
- **THEN** the subject layer MUST have the text regions punched out
- **AND** the background layer MUST have those regions repaired rather than retaining the original glyphs.

#### Scenario: Coordinates are mapped to the canvas

- **WHEN** the analyzed source image dimensions differ from the canvas dimensions
- **THEN** the text layer positions and sizes MUST be scaled proportionally to the canvas.

#### Scenario: User text layers survive repeated extraction

- **WHEN** a document already contains a user-created text layer and decomposition runs again with `include_text=true`
- **THEN** the user-created text layer MUST remain
- **AND** previously OCR-created text layers MUST be replaced rather than duplicated.

#### Scenario: Mock OCR fails the extraction request

- **WHEN** `include_text=true` and OCR resolves to the mock provider
- **THEN** the run MUST fail with `ocr.provider_unavailable`
- **AND** the subject and background layers MUST NOT be committed as a successful decomposition.

#### Scenario: No detected text is a successful result

- **WHEN** a real OCR provider returns zero boxes
- **THEN** the decomposition MUST succeed with the subject and background layers and zero text layers.

#### Scenario: Text extraction is opt-in

- **WHEN** `include_text` is omitted or `false`
- **THEN** the decomposition MUST not call OCR and MUST preserve the existing subject/background result.
