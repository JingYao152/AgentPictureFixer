## Context

参见 `proposal.md` 的动机说明。当前 `ToolRegistry` 已集中管理全部 `ToolSpec` 与 Pydantic 参数校验，`CloudAPIProvider` 已支持 `budget`/`performance`/`custom` Profile，但仅从进程环境变量读取配置；认证仅支持浏览器 `httpOnly` Cookie JWT，外部 Agent 无法通过 MCP 接入。

## Goals / Non-Goals

**Goals:**
- 将现有 `ToolRegistry` 与会话读写能力无重复逻辑地封装为标准 MCP Server（支持本地 `stdio` 与远程 Streamable HTTP）。
- 为多租户用户提供安全的 BYOK 密钥加密存储、Profile 切换与 PAT 令牌管理，且不破坏现有环境变量单机部署体验。

**Non-Goals:**
- 不在前端浏览器 `localStorage` 中明文保存云端 API Key 或由浏览器直连第三方视觉 API（所有视觉调用仍经后端 `CloudAPIProvider` 与 ARQ Worker 统一限流、记账与审计）。
- 不实现 OAuth2 动态客户端注册（DCR）；MCP 远程鉴权采用用户自主签发的 PAT。

## Decisions

- **MCP Server 复用服务层而非绕过 HTTP 契约**：
  - 新增 `backend/app/mcp/server.py`（基于官方 `mcp` SDK），直接调用 `ToolRegistry`、`apply_sync_tool_to_document`、`commit_revision`、`QueueService` 与 `render_document`，避免通过本地 HTTP 回环产生额外序列化开销，同时严格复用 `get_owned_session` 归属校验与 `base_revision_id` 乐观锁。
  - `stdio` 模式通过 CLI 参数或环境变量指定本地用户邮箱/ID（默认开发单用户），Streamable HTTP 模式挂载于 FastAPI `/mcp` 并强制校验 `Authorization: Bearer <PAT>`。
- **BYOK 密钥加密与 Worker 透传**：
  - 新增 `backend/app/services/crypto_svc.py`，使用 `cryptography.fernet.Fernet`（密钥由 `settings.secret_key` 经 HKDF/SHA-256 派生）对用户 API Key 加密后存入 `user_provider_configs` 表。
  - `CloudAPIProvider.for_user(db, user_id)` 在 API 能力查询与 ARQ Worker 执行前加载用户配置并构建隔离的适配器列表（不污染全局单例配置）；Worker 在调用外部模型前释放数据库连接，符合现有连接池规范。
- **PAT 令牌安全设计**：
  - `api_tokens` 表仅保存 `token_prefix`（前 8 位用于 UI 识别）与 `token_hash`（SHA-256），支持 `last_used_at` 与 `revoked_at`；`get_current_user` 优先检查 Cookie JWT，其次检查 `Authorization: Bearer` PAT。

## Risks / Trade-offs

- **生产环境若未修改默认 `SECRET_KEY` 会导致加密密钥弱化** → 现有 `config.py` 已禁止生产环境使用 `DEFAULT_SECRET_KEY` 启动；在 `crypto_svc.py` 补充显式校验与密钥轮换提示。
- **Worker 每次任务按用户构建适配器可能增加少量初始化开销** → 仅在用户存在自定义 BYOK 记录时构建用户级适配器，否则复用默认配置；`httpx.AsyncClient` 连接池按 `(provider, base_url)` 复用或及时关闭。
- **外部 MCP Agent 连续高频调用可能打满队列** → MCP 入队同样经过 `ensure_queue_slot` 每人队列上限与 `CloudAPIProvider` 并发信号量保护。
