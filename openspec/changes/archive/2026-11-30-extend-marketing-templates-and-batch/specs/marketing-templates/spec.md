# Delta Specification: `marketing-templates`

## MODIFIED Requirements

### Requirement: Built-in Marketing Template Catalog

The system SHALL expose an authenticated `GET /api/marketing-templates` endpoint returning both the authenticated user's custom templates and built-in templates across four categories (`ecommerce_hero`, `lifestyle_scene`, `model_showcase`, `promo_poster`) and three delivery aspect ratios (`1:1` at `1080×1080`, `4:5` at `1080×1350`, `9:16` at `1080×1920`). Each template SHALL include a stable `id`, `is_custom` flag, localized English and Simplified Chinese names and descriptions, canvas dimensions, a prompt template, ordered `batch_steps`, and optional default editable text layers.

#### Scenario: Filter catalog by category and aspect ratio
- **WHEN** an authenticated client calls `GET /api/marketing-templates?category=promo_poster&aspect_ratio=9:16`
- **THEN** the response MUST return only templates matching both `promo_poster` and `9:16`

#### Scenario: Custom templates appear alongside built-in templates
- **WHEN** an authenticated user has created a custom marketing template and calls `GET /api/marketing-templates`
- **THEN** the response MUST include the user's custom template with `is_custom=true` and its configured `batch_steps`

## ADDED Requirements

### Requirement: User Custom Marketing Template CRUD

The system SHALL expose `POST /api/marketing-templates`, `PATCH /api/marketing-templates/{template_id}`, and `DELETE /api/marketing-templates/{template_id}` for authenticated users to create, update, and delete their own reusable marketing templates, and SHALL allow `POST /api/marketing-templates/{template_id}/apply` to instantiate both built-in and owner-scoped custom templates. Built-in templates MUST remain immutable (`403` `template.immutable` on `PATCH`/`DELETE`).

#### Scenario: Create, update, apply, and delete a custom template
- **WHEN** an authenticated user creates a custom template via `POST /api/marketing-templates`, updates its name via `PATCH`, applies it via `POST /apply`, and deletes it via `DELETE`
- **THEN** all operations MUST succeed with `201`, `200`, `201`, and `204` respectively, and subsequent `GET /api/marketing-templates` MUST exclude the deleted template

#### Scenario: Reject modification of built-in templates
- **WHEN** a client sends `PATCH` or `DELETE` to `/api/marketing-templates/ecommerce-hero-square`
- **THEN** the API MUST reject the request with `403` and error code `template.immutable`
