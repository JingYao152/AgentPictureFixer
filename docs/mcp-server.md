# MCP Server Access

The backend can expose every registered editing tool over the Model Context
Protocol (MCP), so Claude Code, Cursor, and Claude Desktop can drive the studio
directly. Two transports are available:

- **stdio** for a local client that shares the backend database and Redis.
- **Streamable HTTP** at `POST /mcp` for remote clients, authenticated with a
  Personal Access Token (PAT).

All writes reuse the same ownership checks and `base_revision_id` optimistic
concurrency as the web editor.

## 1. Issue a personal access token

Open **Settings → MCP Access Tokens**, create a token, and copy it once. The
same token can be created from the API:

```bash
curl -X POST http://localhost:8000/api/auth/tokens \
  -H "Content-Type: application/json" \
  -b "access_token=<session-cookie>" \
  -d '{"name":"Claude Code"}'
```

The response contains `token` exactly once; store it in your MCP client
configuration.

## 2. Streamable HTTP setup

The API serves Streamable HTTP MCP at `http://localhost:8000/mcp` (no trailing
slash redirect). Clients must send `Authorization: Bearer <pat>` and
`Accept: application/json, text/event-stream`.

### Claude Code

```bash
export APF_MCP_TOKEN="ast_your_token_here"
claude mcp add --transport http ai-photo-studio http://127.0.0.1:8000/mcp \
  --header "Authorization: Bearer ${APF_MCP_TOKEN}"
```

### GemBridge MCP Hub

Add `ai-photo-studio` to your GemBridge MCP Hub configuration (never commit a
real token; reference an environment variable or local secret store):

```json
{
  "mcpServers": {
    "ai-photo-studio": {
      "transport": "streamable-http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer ${APF_MCP_TOKEN}",
        "Accept": "application/json, text/event-stream"
      }
    }
  }
}
```

### Cursor

Add to `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "ai-photo-studio": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer ast_your_token_here"
      }
    }
  }
}
```

Requests without a valid PAT (or with a revoked PAT) receive HTTP `401`
(`auth.required` or `auth.invalid_token`).

## 3. Local stdio setup

The stdio entry point must run where it can reach PostgreSQL and Redis. Set
`STUDIO_MCP_USER` to the local user's email or UUID; when exactly one active
user exists it may be omitted.

```bash
cd backend
uv sync
STUDIO_MCP_USER=you@example.com uv run python -m app.mcp.server
```

Claude Code configuration:

```json
{
  "mcpServers": {
    "ai-photo-studio": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/absolute/path/to/backend",
        "python",
        "-m",
        "app.mcp.server",
        "--user",
        "you@example.com"
      ],
      "env": {
        "DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/ai_photo_studio",
        "REDIS_URL": "redis://localhost:6379/0",
        "SECRET_KEY": "the-same-secret-as-the-api"
      }
    }
  }
}
```

## 4. Available tools

Every registered `ToolSpec` is listed by `tools/list` with its Pydantic JSON
schema plus two targeting fields:

- `session_id` (required): the editing session to mutate.
- `base_revision_id` (optional): the revision the edit is based on. A stale
  value returns a structured `session.revision_conflict` error instead of
  overwriting concurrent edits.

Five inspection and lifecycle helpers are also exposed:

| Tool | Purpose |
| --- | --- |
| `list_sessions` | List the caller's editing sessions. |
| `get_session_canvas` | Read the active document summary; optional bounded PNG thumbnail. |
| `get_selection` | Read the active selection mask and its undo/redo history. |
| `wait_for_run` | Poll an asynchronous `ToolRun` until it settles or times out. |
| `export_session` | Render the active revision and return a downloadable asset reference. |

Asynchronous tools such as `remove_background`, `decompose_layers`, and
`generate_image` return a `tool_run_id` immediately; pass it to `wait_for_run`
to obtain the terminal status, resulting `new_revision_id`, and provider
provenance metadata.

## 5. Live Streamable HTTP E2E verification

With the local stack (`:8000` API, ARQ worker, PostgreSQL, Redis, and real CV /
OCR / cloud providers) running, execute the environment-gated live MCP workflow
acceptance suite (disposable test user and export artifacts are purged on exit):

```bash
cd backend
E2E=1 uv run pytest -m e2e tests/e2e/test_live_mcp_workflow.py -v -s
```
