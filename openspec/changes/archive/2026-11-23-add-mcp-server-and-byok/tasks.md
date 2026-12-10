## 1. 数据模型、加密与 PAT 鉴权

- [x] 1.1 在 `backend/pyproject.toml` 引入 `mcp` 与 `cryptography`，新增 `api_tokens` 与 `user_provider_configs` ORM 模型及 Alembic 迁移脚本，并实现 `backend/app/services/crypto_svc.py` 密钥派生与加解密。验证：`cd backend && uv run pyright && uv run pytest tests/test_crypto_svc.py -q`。
- [x] 1.2 在 `backend/app/api/auth.py` 新增 `POST /api/auth/tokens`、`GET /api/auth/tokens`、`DELETE /api/auth/tokens/{token_id}`，并扩展 `get_current_user` 支持 `Authorization: Bearer <PAT>` 鉴权。验证：`cd backend && uv run pytest tests/test_auth.py -q`。

## 2. 用户级 BYOK Provider 解析与设置接口

- [x] 2.1 在 `backend/app/api/providers.py` 新增 `GET /api/providers/settings`、`PUT /api/providers/settings`、`POST /api/providers/settings/test`（仅返回脱敏掩码），运行 `just gen-api` 同步前端 SDK。验证：`cd backend && uv run pytest tests/test_provider_settings.py -q`。
- [x] 2.2 在 `backend/app/providers/cloud_provider.py` 与 `backend/app/worker/worker.py` 实现按 `user_id` 解析 BYOK 配置与 Profile 覆盖，并更新 `GET /api/providers/capabilities` 反映当前用户有效能力。验证：`cd backend && uv run pytest tests/test_provider_registry.py tests/test_worker_tools.py -q`。

## 3. MCP Server 协议桥接

- [x] 3.1 新增 `backend/app/mcp/server.py`，将 `ToolRegistry` 全部 `ToolSpec` 自动映射为 MCP Tools，并实现 `list_sessions`、`get_session_canvas`、`get_selection`、`wait_for_run`、`export_session` 工具，复用会话归属校验与 `base_revision_id` 乐观锁。验证：`cd backend && uv run pytest tests/test_mcp_server.py -q`。
- [x] 3.2 支持 `stdio` CLI 入口与 FastAPI `/mcp` Streamable HTTP 挂载（强制 PAT 鉴权），并在 `docs/` 补充 Claude Code / Cursor 接入说明。验证：`cd backend && uv run pytest tests/test_mcp_server.py -k "stdio or http" -q`。

## 4. 前端 Settings UI 与全量验收

- [x] 4.1 在 `frontend/src/pages/settings/SettingsPage.tsx` 新增 **AI Providers & BYOK**（Profile 切换、脱敏密钥输入、连通性测试）与 **MCP Access Tokens**（创建/一次性复制/吊销/复制 MCP 配置片段）面板。验证：`cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test src/pages/settings/__tests__/SettingsPage.test.tsx`。
- [x] 4.2 运行全量后端/前端校验与 E2E 回归测试。验证：`just verify` 与 `cd frontend && pnpm exec playwright test e2e/studio.spec.ts`。
