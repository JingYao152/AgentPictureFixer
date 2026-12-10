# Design: End-to-End Tests for Commercial Features

## Backend E2E (`backend/tests/e2e/test_commercial_features_e2e.py`)

- Follow existing `backend/tests/e2e/test_mock_pipeline.py` conventions:
  - Decorated with `pytest.mark.e2e` and `pytest.mark.skipif(os.getenv("E2E") != "1", ...)`.
  - Reuse `live_module_user`, `upload_png`, `create_session`, `wait_for`, and `fetch_tool_run` from `tests/e2e/helpers.py`.
- **Marketing Templates**:
  - `GET /api/marketing-templates` returns built-in templates; filtering by `category=ecommerce_hero` and `aspect_ratio=4:5` returns matching subset.
  - `POST /api/marketing-templates/{template_id}/apply` with an uploaded `source_asset_id` and `include_text_overlay=True` returns `201`, creates a session with matching canvas dimensions (`1080x1350` for `4:5`) and both raster + text layers.
  - `POST /api/marketing-templates/{template_id}/apply` without `source_asset_id` queues a `generate_image` `ToolRun` that completes via ARQ worker.
- **Batch Processing Pipeline**:
  - Upload 2 synthetic PNG assets via `POST /api/assets/upload`.
  - `POST /api/batch-jobs` with `pipeline_steps: [{"step_type": "adjust_color", "params": {"exposure": 0.2}}, {"step_type": "resize_aspect", "aspect_ratio": "1:1"}]`.
  - Poll `GET /api/batch-jobs/{batch_id}` until `status == "completed"`.
  - Fetch `GET /api/batch-jobs/{batch_id}/export-zip`, open in-memory via `zipfile.ZipFile`, verify `manifest.json` and 2 valid PNGs.
- **Usage & Cost Dashboard**:
  - After running the template and batch jobs, call `GET /api/usage/summary?days=7` and verify `totals.total_runs >= 1`, `totals.total_assets >= 2`, `totals.total_batch_jobs >= 1`, and `len(daily_series) == 7`.
- **SAM Embedding & Decoder**:
  - Call `POST /api/sessions/{session_id}/segment-embedding` with the base layer ID: accept `200` (with `embedding_b64`, `transform_matrix`) if a local encoder is installed, or `503` (`segment.provider_unavailable`) if no local ONNX encoder is present on the host.
  - Call `GET /api/sessions/segmentation/decoder-model`: accept `200` (binary ONNX) or `404` (`segmentation.decoder_not_found` / `not_found`) cleanly without 5xx.

## Frontend Playwright E2E (`frontend/e2e/commercial-features.spec.ts`)

- Follow `frontend/e2e/studio.spec.ts` and `frontend/e2e/stack.ts`:
  - Check `stackProblems()` in `beforeEach` and `test.skip` cleanly if the full local stack is not running.
  - Authenticate via `registerViaUi(page)`.
- **Marketing Template Launch**:
  - On `/workspace`, verify marketing templates section renders, click a template launch button, submit the modal (`subject`), verify navigation to `/editor/:id`.
- **Batch Studio (`/batch`)**:
  - Navigate via `/workspace` link to `/batch`.
  - Attach 2 synthetic PNG buffers via `input[type="file"]`, wait for upload thumbnails, click start batch job, wait for terminal status badge, and verify export ZIP button becomes enabled and triggers a download.
- **Usage Dashboard (`/usage`)**:
  - Navigate via `/workspace` link to `/usage`.
  - Verify KPI cards render, switch window to `7d` and `90d`, and confirm recent runs table/empty state renders without console/page errors.
