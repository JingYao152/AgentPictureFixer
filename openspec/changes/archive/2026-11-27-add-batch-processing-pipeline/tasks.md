# Tasks: Batch Processing Pipeline (`add-batch-processing-pipeline`)

## 1. Database Models, Migration, and Schemas
- [x] 1.1 Add batch error codes (`batch.not_found`, `batch.empty`, `batch.too_large`, `batch.invalid_step`, `batch.no_outputs`) to `backend/app/core/errors.py`.
- [x] 1.2 Create `backend/app/models/batch_job.py` (`BatchJob`, `BatchJobItem`), export from `backend/app/models/__init__.py`, and create Alembic migration `backend/alembic/versions/0011_batch_jobs.py`.
- [x] 1.3 Create `backend/app/schemas/batch.py` defining `BatchStepSpec`, `CreateBatchJobRequest`, `BatchJobItemResponse`, `BatchJobResponse`, and `BatchJobDetailResponse`.

## 2. Batch Execution Service, Worker, and API
- [x] 2.1 Implement `backend/app/services/batch_svc.py` with step execution (`remove_background`, `replace_background`, `apply_style_preset`, `adjust_color`, `resize_aspect`, `upscale`), fault-isolated batch runner, and Redis Pub/Sub event helper.
- [x] 2.2 Register `execute_batch_job` in `backend/app/worker/worker.py` and add enqueue helper in `backend/app/services/queue_svc.py`.
- [x] 2.3 Create `backend/app/api/batch.py` implementing `POST /api/batch-jobs`, `GET /api/batch-jobs`, `GET /api/batch-jobs/{batch_id}`, `POST /api/batch-jobs/{batch_id}/cancel`, `GET /api/batch-jobs/{batch_id}/events` (SSE), and `GET /api/batch-jobs/{batch_id}/export-zip`, and register in `backend/app/api/__init__.py` and `backend/app/main.py`.
- [x] 2.4 Add backend unit tests in `backend/tests/test_batch_pipeline.py` covering creation validation (0, >20, ownership), fault-isolated step execution, cancellation, and ZIP export with `manifest.json`.

## 3. OpenAPI SDK & Frontend Batch Studio UI
- [x] 3.1 Regenerate `backend/openapi.json` and frontend TypeScript SDK via `just gen-api`.
- [x] 3.2 Add `en-US` and `zh-CN` i18n keys for Batch Studio and `batch.*` error codes.
- [x] 3.3 Implement `frontend/src/pages/batch/BatchStudioPage.tsx`, add `/batch` route in `frontend/src/App.tsx`, and add navigation link in `WorkspacePage.tsx`.
- [x] 3.4 Add frontend unit tests in `frontend/src/pages/batch/__tests__/BatchStudioPage.test.tsx`.

## 4. Verification
- [x] 4.1 Run `just check`, backend unit tests, frontend unit tests, and `openspec validate` across both changes.
