# Proposal: End-to-End Tests for Commercial Features (`add-commercial-features-e2e`)

## Why

The November 27 release introduced four commercial-readiness features—Batch Studio (`/batch`), Marketing Scene Templates (`/api/marketing-templates`), Usage & Cost Dashboard (`/usage`), and Browser SAM-2 ONNX Embedding (`/api/sessions/{session_id}/segment-embedding`)—backed by unit tests only. Existing `backend/tests/e2e/` and `frontend/e2e/` suites do not yet verify these workflows end-to-end against a running Postgres/Redis/ARQ/API/Frontend stack.

## What Changes

- Add `backend/tests/e2e/test_commercial_features_e2e.py` (gated by `E2E=1`) covering:
  - Marketing template catalog listing, category/ratio filtering, and `POST /api/marketing-templates/{template_id}/apply` (both with `source_asset_id` and async `generate_image` fallback).
  - Multi-image batch job creation (`POST /api/batch-jobs`), ARQ worker execution (`remove_background` / `resize_aspect` / `adjust_color`), detail polling, and ZIP export verification (`manifest.json` + PNG outputs).
  - Usage & Cost summary (`GET /api/usage/summary?days=7`) validating run counts, asset/storage totals, and quota utilization after real runs.
  - SAM embedding endpoint (`POST /api/sessions/{session_id}/segment-embedding`) and decoder model endpoint (`GET /api/sessions/segmentation/decoder-model`) contract & graceful unavailability handling.
- Add `frontend/e2e/commercial-features.spec.ts` (Playwright) covering:
  - Workspace navigation to `/batch` and `/usage`.
  - Marketing template gallery filtering and launching a new editor session from Workspace.
  - Batch Studio multi-file upload, pipeline execution, and ZIP export trigger.
  - Usage Dashboard KPI rendering and `7d`/`30d`/`90d` window switching.

## Capabilities

### New Capabilities

<!-- None: pure E2E test coverage addition (`skip_specs: true`). -->

### Modified Capabilities

<!-- None: no production API or LayerDocument behavior changes. -->

## Impact

- **Backend tests**: New `backend/tests/e2e/test_commercial_features_e2e.py`.
- **Frontend tests**: New `frontend/e2e/commercial-features.spec.ts`.
- **Production code**: None.
