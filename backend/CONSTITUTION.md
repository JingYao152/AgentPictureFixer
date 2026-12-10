# AI Photo Studio — Backend Engineering Constitution

## 1. Google Python Style & Strict Typing
- Target: Python 3.13+.
- Type annotations: 100% complete on all public functions, classes, and methods.
- Generics: Use modern built-in generics (`list[str]`, `dict[str, Any]`, `tuple[int, ...]`) and union syntax (`str | None`).
- Imports: Absolute imports only (`from app.services...`). Relative imports (`from ..models...`) are banned.
- Docstrings: Google style (`Args:`, `Returns:`, `Raises:`).
- Type checking: Do NOT move types used in Pydantic models or SQLAlchemy mapped columns into `if TYPE_CHECKING:` blocks.

## 2. Layering Architecture
- `app/api/`: Routers and HTTP/SSE endpoints only. No business logic.
- `app/services/`: Core business logic, plan validation, session orchestration.
- `app/models/`: SQLAlchemy 2.0 ORM models with `Mapped[...]`.
- `app/schemas/`: Pydantic v2 schemas and data contracts.
- `app/agent/`: Execution-mode router, LangGraph plan graph, ReAct loop, planner, validator.
- `app/tools/`: 28 ToolSpecs (17 `SYNC_DOCUMENT`, 11 `ASYNC_WORKER`) and registry.
- `app/providers/`: Task-oriented vision adapters (mock, OpenAI-compatible, NVIDIA genai, fal, DashScope, local CV).
- `app/worker/`: ARQ background worker and Redis Pub/Sub integration.
- `app/mcp/`: MCP server exposing the tool registry over the Model Context Protocol.

## 3. Verification Commands
- `uv run ruff check --fix .`
- `uv run ruff format .`
- `uv run pyright`
- `uv run pytest`

## 4. Async Runtime Sizing
- `DB_POOL_SIZE` must cover concurrent database-bound API requests plus the worker's `MAX_JOBS` and headroom: `DB_POOL_SIZE + DB_MAX_OVERFLOW >= peak_api_db_requests + WORKER_MAX_JOBS + 2`. Defaults are 10 + 20 with a 5s acquire timeout, which exceeds the API's expected concurrency for one process.
- SSE streams never hold a pooled connection; idle editor tabs do not count against the pool.
- `WORKER_JOB_TIMEOUT_SECONDS` is the ARQ backstop and must stay above every per-tool deadline in `TOOL_DEADLINE_SECONDS` (`app/core/config.py`). Raise both together when a provider's timeout or retry budget grows.
- `USER_MAX_QUEUED_RUNS` bounds queue growth per user; `PROVIDER_CONCURRENCY_LIMIT` and `USER_CONCURRENCY_LIMIT` cap simultaneous provider calls per process.

