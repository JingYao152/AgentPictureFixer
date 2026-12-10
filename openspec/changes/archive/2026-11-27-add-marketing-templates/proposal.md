# Proposal: Marketing Scene Templates (`add-marketing-templates`)

## Why

The architecture blueprint (`ARCHITECTURE.md`, Module 10 / Milestone 5) calls for one-click marketing deliverable generation—e-commerce hero images, lifestyle scenes, model showcases, and promotional posters tailored to `1:1`, `4:5`, and `9:16` ad aspect ratios. Today the studio only offers color grading presets (`style_presets`), forcing users to manually configure canvas dimensions, compose marketing prompts, and position headline overlays from scratch.

## What Changes

- Add a read-only built-in marketing template catalog (`GET /api/marketing-templates`) with category and aspect-ratio filters covering e-commerce hero (`ecommerce_hero`), lifestyle scene (`lifestyle_scene`), model showcase (`model_showcase`), and promotional poster (`promo_poster`) templates across `1:1` (`1080×1080`), `4:5` (`1080×1350`), and `9:16` (`1080×1920`).
- Add `POST /api/marketing-templates/{template_id}/apply` to create a pre-configured `EditSession` with the template's canvas dimensions, optional editable text overlay layers, and either an uploaded `source_asset_id` or an automatically queued `generate_image` `ToolRun` using the template's resolved prompt.
- Sync the frontend OpenAPI TypeScript SDK and add a Marketing Templates gallery and launch modal on the Workspace page with full `en-US` and `zh-CN` localization.

## Impact

- **Backend**: New schema (`app/schemas/marketing_template.py`), router (`app/api/marketing_templates.py`), error code (`template.not_found`), and unit tests. No database migration required.
- **Frontend**: New `features/marketing-templates/` gallery & launch modal integrated into `WorkspacePage.tsx`, i18n keys, and Vitest component tests.
- **Non-goals**: User-authored custom template CRUD or third-party ad platform publishing are out of scope for this change.
