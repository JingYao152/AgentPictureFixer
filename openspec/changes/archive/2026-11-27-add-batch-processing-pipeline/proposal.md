# Proposal: Batch Processing Pipeline (`add-batch-processing-pipeline`)

## Why

The architecture blueprint (`ARCHITECTURE.md`, Module 10 / Milestone 5) requires batch processing of up to 20 uploaded images through a unified editing pipeline with live per-image success/failure reporting and one-click ZIP export. Currently, `POST /api/sessions/{session_id}/export-batch` only packages already-edited candidates/revisions inside a single session, leaving users without a multi-image batch processing workflow.

## What Changes

- Add persistent `batch_jobs` and `batch_job_items` PostgreSQL tables (Alembic migration `0011_batch_jobs.py`) tracking per-batch pipeline steps and per-item execution status, progress, output asset, and error details.
- Add authenticated batch APIs under `/api/batch-jobs`:
  - `POST /api/batch-jobs` (validate 1–20 owned assets and 1–5 ordered pipeline steps, persist rows, enqueue ARQ worker job)
  - `GET /api/batch-jobs` and `GET /api/batch-jobs/{batch_id}`
  - `POST /api/batch-jobs/{batch_id}/cancel`
  - `GET /api/batch-jobs/{batch_id}/events` (SSE live progress via Redis Pub/Sub with subscribe-then-snapshot replay)
  - `GET /api/batch-jobs/{batch_id}/export-zip` (stream ZIP archive of succeeded outputs plus `manifest.json`)
- Register `execute_batch_job` in the ARQ worker supporting ordered combinations of `remove_background`, `replace_background`, `apply_style_preset`, `adjust_color`, `resize_aspect`, and `upscale`, isolating individual item failures so remaining items still complete.
- Sync the frontend OpenAPI TypeScript SDK and build a dedicated `/batch` Batch Studio page accessible from Workspace navigation with multi-file drag-and-drop upload (up to 20 images), pipeline step builder, live SSE progress grid, failure breakdown, and one-click ZIP download.

## Impact

- **Backend**: New models (`batch_job.py`), migration (`0011_batch_jobs.py`), schemas (`batch.py`), service (`batch_svc.py`), router (`batch.py`), ARQ worker job (`execute_batch_job`), error codes (`batch.*`), and unit tests.
- **Frontend**: New `/batch` route (`BatchStudioPage.tsx`), Workspace nav link, i18n keys (`en-US` / `zh-CN`), and Vitest component tests.
