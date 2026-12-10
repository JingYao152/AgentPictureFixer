# Design: Marketing Scene Templates (`add-marketing-templates`)

## Context

`style_presets.py` already establishes a clean pattern for read-only built-in catalogs backed by frozen Pydantic v2 models (`ConfigDict(frozen=True, extra="forbid")`). Marketing templates extend this pattern to full session creation, canvas sizing, optional text-layer bootstrapping, and candidate image generation.

## Decisions

1. **In-code immutable catalog (`backend/app/schemas/marketing_template.py`)**:
   - Store 8 curated templates covering `ecommerce_hero`, `lifestyle_scene`, `model_showcase`, and `promo_poster` across `1:1` (`1080×1080`), `4:5` (`1080×1350`), and `9:16` (`1080×1920`).
   - Avoid adding a database table for static built-in templates; keep the catalog deterministic, typed, and version-controlled.
2. **Reuse existing session + revision + ARQ generation pipeline**:
   - `POST /api/marketing-templates/{template_id}/apply` creates an `EditSession`, builds a `LayerDocument` with optional `LayerNode(kind="text", ...)` entries from the template's `default_text_layers` (and optional `source_asset_id` base layer), commits Revision 0, and—when no `source_asset_id` is supplied—enqueues `execute_tool_job` (`generate_image`) through the existing `enqueue_tool_job` helper and quota checks.
   - Generation dimensions are capped to provider-safe multiples of 64 matching the template's aspect ratio (`1:1` → `1024×1024`, `4:5` → `896×1152`, `9:16` → `768×1344`) while the `LayerDocument` canvas uses standard social/e-commerce pixel dimensions (`1080×1080`, `1080×1350`, `1080×1920`).
3. **Frontend Workspace integration**:
   - Render a `MarketingTemplatesSection` directly on `WorkspacePage.tsx` with category tabs and glassmorphism cards styled with existing Apple HIG CSS variables.
   - Launch via a focused `MarketingTemplateModal` so users can customize the subject prompt, candidate count (`1`, `2`, `4`), and text overlay inclusion before entering `/editor/:sessionId`.
