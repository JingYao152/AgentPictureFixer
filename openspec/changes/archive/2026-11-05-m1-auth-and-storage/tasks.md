## 1. Authentication & Security Engine

- [x] 1.1 Implement password hashing, JWT encoding/decoding, and cookie handlers in `backend/app/core/security.py`, and verify via `cd backend && uv run pyright app/core/security.py`
- [x] 1.2 Implement user schemas and authentication router in `backend/app/schemas/auth.py` and `backend/app/api/auth.py`, and verify via `cd backend && uv run pyright app/api/auth.py`
- [x] 1.3 Write authentication tests in `backend/tests/test_auth.py` covering registration, password verification, cookie issuance, and unauthorized rejection, and verify via `cd backend && uv run pytest tests/test_auth.py`

## 2. Pluggable Storage Service & BlurHash Pipeline

- [x] 2.1 Implement multi-backend `StorageService` in `backend/app/services/storage_svc.py` supporting local filesystem and S3 presigned URLs, and verify via `cd backend && uv run pyright app/services/storage_svc.py`
- [x] 2.2 Implement BlurHash computation and pyvips image metadata extraction in `backend/app/services/image_svc.py`, and verify via `cd backend && uv run pyright app/services/image_svc.py`
- [x] 2.3 Write storage and image service unit tests in `backend/tests/test_storage.py`, and verify via `cd backend && uv run pytest tests/test_storage.py`

## 3. Edit Sessions API & FastAPI Assembly

- [x] 3.1 Implement session schemas and routes (`POST /api/sessions`, `GET /api/sessions`, `GET /api/sessions/{session_id}`) in `backend/app/schemas/session.py` and `backend/app/api/sessions.py`, and verify via `cd backend && uv run pyright app/api/sessions.py`
- [x] 3.2 Assemble FastAPI application in `backend/app/main.py` with CORS, exception handlers, and route registration, and verify via `cd backend && uv run pyright app/main.py`
- [x] 3.3 Write session integration tests in `backend/tests/test_sessions.py`, and verify via `cd backend && uv run pytest tests/test_sessions.py`

## 4. OpenAPI Contract & Full Stack Quality Check

- [x] 4.1 Run OpenAPI TypeScript SDK generation and full project quality check, and verify via `just gen-api && just check`
