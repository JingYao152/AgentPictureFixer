## 1. Multi-Layer Canvas Schema Implementation

- [x] 1.1 Implement `backend/app/schemas/layer_doc.py` containing `ColorAdjustments`, `CropBox`, `Transform2D`, `LayerNode`, and `LayerDocument` with full bounds and Google docstrings, and verify via `cd backend && uv run pyright app/schemas/layer_doc.py`
- [x] 1.2 Write comprehensive schema tests in `backend/tests/test_schemas.py` testing default generation, serialization, and boundary rejection, and verify via `cd backend && uv run pytest tests/test_schemas.py`

## 2. Core Relational Database ORM Models

- [x] 2.1 Implement SQLAlchemy 2.0 declarative base in `backend/app/models/base.py` and 6 core entity models in `backend/app/models/` (`user.py`, `asset.py`, `session.py`, `revision.py`, `plan.py`, `tool_run.py`) with `Mapped[...]` typing, and verify via `cd backend && uv run pyright app/models`
- [x] 2.2 Re-export all models in `backend/app/models/__init__.py` and write model relationship tests in `backend/tests/test_models.py`, and verify via `cd backend && uv run pytest tests/test_models.py`

## 3. Database Engine & Alembic Migration Setup

- [x] 3.1 Implement application configuration in `backend/app/core/config.py` and asynchronous session manager in `backend/app/core/database.py`, and verify via `cd backend && uv run pyright app/core`
- [x] 3.2 Configure `backend/alembic/env.py` and `backend/alembic.ini` for asyncpg, and generate initial migration script `0001_initial_core_models.py` covering all 6 tables, and verify via `cd backend && uv run ruff check alembic`

## 4. Verification & Code Quality Validation

- [x] 4.1 Run full backend linting, formatting, strict type checking, and unit tests, and verify via `just check-backend && cd backend && uv run pytest`
