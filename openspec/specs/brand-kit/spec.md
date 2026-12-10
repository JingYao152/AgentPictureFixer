# brand-kit Specification

## Purpose
Defines user-scoped Brand Kits (logo, palette, primary font, style prompt, reference assets) and their runtime resolution across marketing templates and batch jobs.

## Requirements

### Requirement: Persistent Owner-Scoped Brand Kit CRUD and Runtime Asset Filtering
The system SHALL persist user-owned `BrandKit` records (`brand_kits`, `user_id` FK `users.id ON DELETE CASCADE`) and expose `/api/brand-kits` CRUD endpoints. `POST` and `PATCH` MUST validate ownership of `logo_asset_id` and `reference_asset_ids` (`404` `asset.not_found` on mismatch), while runtime consumers SHALL automatically filter out deleted or stale `reference_asset_ids`.

#### Scenario: Create, update, list, and delete a Brand Kit
- **WHEN** an authenticated user creates a Brand Kit with an owned logo asset, 3 hex palette colors, primary font `"Noto Sans SC"`, and style prompt via `POST /api/brand-kits`, updates its palette via `PATCH`, and deletes it via `DELETE`
- **THEN** the API MUST return `201`, `200`, and `204` respectively, and subsequent `GET /api/brand-kits` MUST reflect each state change.

#### Scenario: Reject unowned asset reference on write and filter stale references at runtime
- **WHEN** a user submits `POST` or `PATCH /api/brand-kits` referencing an asset owned by another user
- **THEN** the API MUST return `404` (`asset.not_found`); and if an owned reference asset is later deleted before template or batch execution, runtime resolution MUST silently drop the deleted ID and succeed.

### Requirement: Accessible Native Dialog Brand Kit Manager UI
The frontend SHALL provide `BrandKitManagerModal.tsx` implemented with a native HTML `<dialog>` element (`showModal()` / `close()`) supporting `Escape` key dismissal, keyboard accessibility, and EN/ZH i18n, allowing users to create, edit, and delete Brand Kits from Workspace and Batch Studio.

#### Scenario: Open, save, and Escape-dismiss BrandKitManagerModal
- **WHEN** a user opens `BrandKitManagerModal`, creates a Brand Kit, or presses `Escape`
- **THEN** the modal MUST render inside a native `<dialog>`, invalidate `["brand-kits"]` on save, and close cleanly on `Escape`.

### Requirement: Safe Brand Logo Compositing and Input Validation
Batch logo compositing SHALL normalize colorspace to 8-bit sRGB, scale proportionally within both width and height bounds, and pre-validate logo files before processing items; Brand Kit and text replacement inputs SHALL reject whitespace-only values.

#### Scenario: Corrupted logo or non-sRGB base image in batch job
- **WHEN** a batch job includes a corrupted brand logo or non-sRGB base image
- **THEN** corrupted logos log a warning and skip compositing without failing batch items, and valid logos composite cleanly in 8-bit sRGB within dual width/height bounds
