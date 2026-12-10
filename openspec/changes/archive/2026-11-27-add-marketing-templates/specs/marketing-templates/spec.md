# marketing-templates Specification

## ADDED Requirements

### Requirement: Built-in Marketing Template Catalog

The system SHALL expose an authenticated `GET /api/marketing-templates` endpoint returning built-in templates across four categories (`ecommerce_hero`, `lifestyle_scene`, `model_showcase`, `promo_poster`) and three delivery aspect ratios (`1:1` at `1080×1080`, `4:5` at `1080×1350`, `9:16` at `1080×1920`). Each template SHALL include a stable `id`, localized English and Simplified Chinese names and descriptions, canvas dimensions, a prompt template, and optional default editable text layers.

#### Scenario: Filter catalog by category and aspect ratio
- **WHEN** an authenticated client calls `GET /api/marketing-templates?category=promo_poster&aspect_ratio=9:16`
- **THEN** the response MUST return only templates matching both `promo_poster` and `9:16`

### Requirement: One-Click Template Application

The system SHALL expose `POST /api/marketing-templates/{template_id}/apply` to instantiate a new `EditSession` sized to the template's `canvas_width` and `canvas_height`. When `source_asset_id` is omitted, the endpoint SHALL resolve the template prompt with the user's `subject_prompt` (falling back to the template default) and enqueue a `generate_image` `ToolRun` with matching dimensions. When `include_text_overlay` is true and the template defines default text layers, those layers SHALL be committed into the initial `LayerDocument`.

#### Scenario: Launch template in text-to-image mode
- **WHEN** an authenticated client posts to `/api/marketing-templates/ecommerce-hero-square/apply` with `subject_prompt="matte ceramic coffee mug"` and `candidate_count=2`
- **THEN** the API MUST return `201`, create a `1080×1080` session, persist initial revision layers, and enqueue a `generate_image` run carrying the resolved prompt and `count=2`

#### Scenario: Launch template with an existing uploaded asset
- **WHEN** an authenticated client applies a template with an owned `source_asset_id`
- **THEN** the API MUST mount that asset as the base raster layer in the new session without queuing a `generate_image` run

#### Scenario: Unknown template identifier
- **WHEN** a client calls `/api/marketing-templates/nonexistent/apply`
- **THEN** the API MUST return `404` with error code `template.not_found`

### Requirement: Workspace Template Gallery UI

The Workspace page SHALL display the localized marketing template gallery with category filter controls, aspect-ratio badges, and a launch modal allowing users to customize the subject prompt, candidate count, and text-overlay toggle before navigating to `/editor/:sessionId`.

#### Scenario: Filter and launch a marketing template from Workspace
- **WHEN** a user filters templates by category, selects a template card, enters a subject description, and confirms launch
- **THEN** the client MUST call `POST /api/marketing-templates/{template_id}/apply` and navigate to the newly created editor session
