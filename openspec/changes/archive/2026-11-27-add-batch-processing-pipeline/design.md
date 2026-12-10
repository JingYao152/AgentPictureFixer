# Design: Batch Processing Pipeline (`add-batch-processing-pipeline`)

## Context

`AgentPictureFixer` already has:
- `StorageService` & `Asset` persistence (`app/models/asset.py`)
- `CloudAPIProvider` / `BaseVisionProvider` for `remove_background`, `generate`, `upscale`
- `render_document` (`app/services/render_svc.py`) for applying `ColorAdjustments` and `STYLE_PRESETS`
- ARQ worker (`app/worker/worker.py`) and Redis Pub/Sub SSE streaming (`app/api/events.py`)
- ZIP creation pattern in `app/api/export.py`

## Decisions

1. **Dedicated `batch_jobs` + `batch_job_items` schema (`0011_batch_jobs.py`)**:
   - Decouple batch processing from single-canvas `EditSession` so 20 independent source images don't pollute the user's recent single-image sessions list.
   - Store `pipeline_steps` as validated JSONB on `BatchJob`, and per-item `source_asset_id`, `output_asset_id`, `status`, `progress`, `error_code`, `error_message` on `BatchJobItem`.
2. **Self-contained pipeline step runner (`backend/app/services/batch_svc.py`)**:
   - Each step operates on in-memory `bytes -> bytes`:
     - `remove_background`: calls `provider.run_task(VisionTask.REMOVE_BACKGROUND, ...)`
     - `replace_background`: removes background, generates backdrop matching image size via `VisionTask.GENERATE`, and composites subject over backdrop with `pyvips`
     - `apply_style_preset`: resolves preset from `STYLE_PRESETS` and renders via `render_document`
     - `adjust_color`: renders explicit `ColorAdjustments` via `render_document`
     - `resize_aspect`: center-crops/scales image to target aspect ratio (`1:1` 1080×1080, `4:5` 1080×1350, `9:16` 1080×1920, `16:9` 1920×1080, `4:3` 1440×1080) using `pyvips.Image.smartcrop` / `thumbnail_image`
     - `upscale`: calls `provider.run_task(VisionTask.UPSCALE, scale=step.scale)`
   - Respect user BYOK provider config (`CloudAPIProvider.for_user`) when configured.
   - Check cancellation before each item so `POST /api/batch-jobs/{id}/cancel` stops remaining queued items cleanly.
3. **SSE & ZIP export**:
   - Reuse the subscribe-before-snapshot pattern on channel `batch:{batch_id}:events`.
   - ZIP export writes `{index:02d}_{stem}.png` (deduplicated) + `manifest.json` with counts and per-item status/errors.
4. **Frontend `/batch` page**:
   - Add `<Route path="/batch" element={<BatchStudioPage />} />` inside `AuthGuard` and a Workspace top-nav link.
   - Upload files sequentially/bounded via existing `POST /api/assets/upload`, enforce the 20-image cap client-side as well as server-side, and subscribe to SSE with automatic polling fallback on completion.
