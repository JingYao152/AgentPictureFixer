# marketing-templates Specification

## Purpose
Defines built-in and user-defined commercial marketing scene templates, prompt interpolation, Brand Kit logo bounding, and one-click editor/batch launching.

## Requirements

### Requirement: Built-in Marketing Template Catalog

The system SHALL expose an authenticated `GET /api/marketing-templates` endpoint returning both the authenticated user's custom templates and built-in templates across four categories (`ecommerce_hero`, `lifestyle_scene`, `model_showcase`, `promo_poster`) and three delivery aspect ratios (`1:1` at `1080×1080`, `4:5` at `1080×1350`, `9:16` at `1080×1920`). Each template SHALL include a stable `id`, `is_custom` flag, localized English and Simplified Chinese names and descriptions, canvas dimensions, a prompt template, ordered `batch_steps`, and optional default editable text layers.

#### Scenario: Filter catalog by category and aspect ratio
- **WHEN** an authenticated client calls `GET /api/marketing-templates?category=promo_poster&aspect_ratio=9:16`
- **THEN** the response MUST return only templates matching both `promo_poster` and `9:16`

#### Scenario: Custom templates appear alongside built-in templates
- **WHEN** an authenticated user has created a custom marketing template and calls `GET /api/marketing-templates`
- **THEN** the response MUST include the user's custom template with `is_custom=true` and its configured `batch_steps`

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

### Requirement: User Custom Marketing Template CRUD

The system SHALL expose `POST /api/marketing-templates`, `PATCH /api/marketing-templates/{template_id}`, and `DELETE /api/marketing-templates/{template_id}` for authenticated users to create, update, and delete their own reusable marketing templates, and SHALL allow `POST /api/marketing-templates/{template_id}/apply` to instantiate both built-in and owner-scoped custom templates. Built-in templates MUST remain immutable (`403` `template.immutable` on `PATCH`/`DELETE`).

#### Scenario: Create, update, apply, and delete a custom template
- **WHEN** an authenticated user creates a custom template via `POST /api/marketing-templates`, updates its name via `PATCH`, applies it via `POST /apply`, and deletes it via `DELETE`
- **THEN** all operations MUST succeed with `201`, `200`, `201`, and `204` respectively, and subsequent `GET /api/marketing-templates` MUST exclude the deleted template

#### Scenario: Reject modification of built-in templates
- **WHEN** a client sends `PATCH` or `DELETE` to `/api/marketing-templates/ecommerce-hero-square`
- **THEN** the API MUST reject the request with `403` and error code `template.immutable`

### Requirement: Brand Kit Binding on Custom Marketing Templates
`user_marketing_templates` and its CRUD/apply schemas SHALL support optional `brand_kit_id` (`ON DELETE SET NULL`). `POST /api/marketing-templates/{template_id}/apply` SHALL filter stale `reference_asset_ids`, append `brand_kit.style_prompt`, apply `primary_font` and `palette[0]` to default text layers, and optionally mount `logo_asset_id`. `CustomTemplateModal` SHALL provide a localized Brand Kit selector.

#### Scenario: Apply a custom marketing template bound to a Brand Kit
- **WHEN** an authenticated user applies a custom template bound to a `BrandKit` with `primary_font="Noto Sans SC"`, `palette=["#D9232E"]`, and `style_prompt="minimalist warm studio"`
- **THEN** the created session's `resolved_prompt` MUST include `"minimalist warm studio"` and default text layers in Revision 0 MUST inherit `font_family="Noto Sans SC"` and `font_color="#D9232E"`.

#### Scenario: Deleting a Brand Kit unbinds linked templates cleanly
- **WHEN** a user deletes a `BrandKit` linked to an existing custom marketing template
- **THEN** the template MUST remain valid with `brand_kit_id=null` and continue to be listable and applicable.

### Requirement: Dual-Axis Brand Kit Logo Bounding in Marketing Templates
When applying a custom marketing template bound to a Brand Kit with a logo, the backend SHALL scale the logo proportionally within both maximum width (`12%` of `canvas_width`) and maximum height (`12%` of `canvas_height`) bounds so tall logos cannot overflow the canvas vertically.

#### Scenario: Tall vertical Brand Kit logo stays within canvas height bound
- **WHEN** a user applies a template bound to a Brand Kit whose logo has a `1:4` tall aspect ratio onto a `1200×628` canvas
- **THEN** the placed logo layer's rendered height MUST NOT exceed `628 * 0.12` while preserving aspect ratio.
