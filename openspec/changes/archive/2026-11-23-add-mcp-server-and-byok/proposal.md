## Why

外部 Coding/Desktop Agent（Claude Code、Cursor、Claude Desktop）通过 MCP 协议直接操控专业修图软件已成为 2026 年开源生态的重要分发入口，而我们已有的规范化 `ToolSpec` 与乐观锁 Revision 机制尚未对外暴露；同时，开源自部署与 SaaS 用户目前无法在界面中配置自己的 API Key（BYOK）或切换 `budget`/`performance`/`custom` Provider Profile，限制了零成本自托管与多模型灵活切换。

## What Changes

- **MCP Server 协议暴露（Editor-as-MCP-Tool）**：
  - 新增 `backend/app/mcp/server.py`（基于官方 `mcp` Python SDK），支持 `stdio` 与 Streamable HTTP 传输，将 `ToolRegistry` 中的全部 `ToolSpec` 自动映射为 MCP Tools，并补充只读/辅助工具（`list_sessions`、`get_session_canvas`、`get_selection`、`wait_for_run`、`export_session`）。
  - 所有 MCP 写操作复用现有会话归属校验、`apply_sync_tool_to_document`、`QueueService` 与 `base_revision_id` 乐观锁，确保与 Web 编辑器并发操作安全。
  - 新增用户级 Personal Access Token（`api_tokens` 表，SHA-256 哈希存储，支持创建与吊销）用于 MCP HTTP/CLI 鉴权。
- **用户级 BYOK 与 Provider Profile 配置**：
  - 新增 `user_provider_configs` 表（使用服务端 `SECRET_KEY` 派生密钥加密存储用户 API Key，接口仅返回脱敏掩码如 `sk-****1234`），支持用户配置 `profile`（`budget | performance | custom`）及 `dashscope` / `fal` / `nvidia` / `openai` 凭据与模型覆盖。
  - `CloudAPIProvider` 与 `GET /api/providers/capabilities` 支持按 `user_id` 解析有效配置（用户 BYOK 优先，未配置时回退系统环境变量）。
  - `SettingsPage` 新增 **AI Providers & BYOK** 与 **MCP Access Tokens** 面板，支持连通性测试与一键复制 Claude Code / Cursor MCP 配置片段。

## Capabilities

### New Capabilities

- `mcp-server-bridge`: 定义基于 `ToolRegistry` 的 MCP Server 工具暴露、会话读取/等待/导出工具、PAT 鉴权与乐观锁并发保护契约。
- `byok-provider-settings`: 定义用户级加密 API Key 存储、脱敏回显、连通性测试与按用户解析 Provider Profile 的契约。

### Modified Capabilities

- `provider-registry`: 扩展 `CloudAPIProvider` 与 `/api/providers/capabilities` 支持按用户 BYOK 配置覆盖全局环境变量。
- `auth-and-storage`: 增加用户 Personal Access Token（PAT）的签发、校验与吊销契约。

## Impact

- **后端**：`backend/pyproject.toml`（新增 `mcp`、`cryptography`）、Alembic 迁移（`api_tokens` 与 `user_provider_configs` 表）、`backend/app/mcp/server.py`、`backend/app/api/auth.py`、`backend/app/api/providers.py`、`backend/app/providers/cloud_provider.py`、`backend/app/services/crypto_svc.py`。
- **前端**：`pnpm gen:api` 同步 SDK；`frontend/src/pages/settings/SettingsPage.tsx` 新增 BYOK 与 MCP Token 管理面板。
