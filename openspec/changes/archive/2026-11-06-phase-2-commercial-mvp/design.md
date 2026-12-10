## Context

系统当前处于 MVP 骨架完成阶段，见 `proposal.md`。为支撑商业化交付，本设计在不破坏既有 `LayerDocument` 与 `ToolSpec` 契约的前提下，解决认证薄弱、单页无路由、无图片上传、多步规划未接通、Worker工具未落盘、画布修改未持久化以及导出未打通等问题。

## Goals / Non-Goals

**Goals:**
- 数据库演进：扩展 `User` 模型以支持可空密码，新增 `OAuthAccount` 表，编写 Alembic 迁移 `0003_auth_sso_and_verification.py`。
- 邮件与身份验证：基于 Redis 状态机实现 6 位数字验证码（OTP）及 60s 冷却防刷，支持可插拔邮件网关（`ConsoleEmailSender`、`SmtpEmailSender`、`ResendHttpEmailSender`）；支持通用 OAuth2/OIDC SSO（Google、GitHub、企业 OIDC）及多渠道自动合并。
- 资产与会话生命周期：新增 `POST /api/assets/upload`（支持 JPG/PNG/WebP，`pyvips` 元数据与 blurhash 提取）；新增 `PATCH /api/sessions/{id}`（支持重命名与 `LayerDocument` 快照提交生成新 `Revision`）与 `DELETE /api/sessions/{id}`。
- 前端路由与多视图：引入 `react-router`，构建 `AuthGuard` 与 `GuestGuard`，分离四大独立视图（`/login`、`/workspace`、`/editor/:sessionId`、`/settings`），提供 Apple HIG 毛玻璃风格与弹簧物理动效。
- 智能体与工具链闭环：灵动岛 `AgentBar` 接入 `/plans` 多步规划，多步任务弹出 `PlanReviewCard` 供用户审查并一键确认；Worker 补齐 9 大异步工具真实落盘逻辑；前端导出对接 `pyvips` 单图与批量 ZIP 真实下载流。

**Non-Goals:**
- 计费与订阅支付系统（Stripe、微信支付等留待商业运营阶段）。
- 多人实时协同画布（基于 WebSocket CRDT / Yjs 架构留待后续专项演进）。
- 自建专有 GPU 推理集群（继续基于 `BaseVisionProvider` 抽象接入 Codex Magpie / OpenAI 兼容接口并保持 `MockVisionProvider` 零成本开发体验）。

## Decisions

### 1. 验证码与防刷限流基于 Redis TTL 而非 DB 表
- **方案**：使用 Redis 键 `auth:otp:{purpose}:{email}`（TTL 300s）存储验证码，`auth:otp_cooldown:{email}`（TTL 60s）作为防重发冷却，`auth:otp_attempts:{email}` 记录错误次数。
- **理由**：验证码属于高频临时数据，利用 Redis TTL 自动过期免去数据库定时垃圾回收，天然支持原子递增与过期控制。
- **替代方案**：PostgreSQL 专用验证码表（需维护清理任务，开销大且增加数据库 IO）。

### 2. 轻量原生 httpx 实现 OAuth2/OIDC SSO 流程
- **方案**：在 `SSOService` 中使用项目已有的 `httpx.AsyncClient` 实现通用的 OAuth2 Authorization Code + State 模式，生成授权链接、校验 Redis `state`、换取 Token 并抓取 User Profile。
- **理由**：零引入重型第三方认证库（如 authlib 或 python-social-auth），保持依赖精简，且能够灵活适配 Google、GitHub 与各类企业自定义 OIDC 规范。

### 3. 前端多路由解耦与会话 URL 驱动
- **方案**：引入 `react-router`，将原本混在 `App.tsx` 中的登录弹窗和编辑器完全拆离。编辑器通过 `/editor/:sessionId` 严格通过 URL 路由参数驱动，不再产生“打开应用无条件自动新建空会话”的副作用。
- **理由**：使用户可以在工作台（`/workspace`）浏览历史工程，选择进入不同项目，或通过分享 URL 访问特定画布；同时降低单组件复杂度。

### 4. 画布状态前端防抖提交与 Revision 链式递增
- **方案**：前端在 `useDocumentHistory` 中执行调色、图层变换等内存级即时更新，并通过 500ms 防抖调用 `PATCH /api/sessions/{session_id}`，提交当前 `LayerDocument` 快照，后端校验后递增生成新 `Revision`。
- **理由**：保持高帧率（60fps）拖拽与调色交互的同时，确保页面刷新或切换会话后工程状态不丢失。

## Risks / Trade-offs

- **[第三方 SSO 邮箱被仿冒或未验证]** → 仅信任带有 `email_verified=True` 的三方返回信息；未验证邮箱不执行自动绑定，防止账号冒领。
- **[高频调色导致数据库 Revision 数量剧增]** → 前端实施 500ms 防抖同步，仅在连续调节停顿时触发后端保存，并在前端由内存历史栈接管即时撤销/重做。
- **[Worker 处理大文件耗时过长导致连接超时]** → 维持原有 ARQ 异步入队架构，所有异步操作均通过 Redis Pub/Sub 与 SSE 事件流回传实时进度，并保持断线快照恢复。

## Migration Plan

1. 执行数据库迁移：`cd backend && uv run alembic upgrade head`，生成 `oauth_accounts` 表并放宽 `users.password_hash` 为可空。
2. 运行 `just gen-api`，依据更新后的后端 Pydantic schemas 重新生成前端 TypeScript SDK。
3. 前端安装 `react-router`，重构目录为 `pages/`、`routes/`，执行 `pnpm tsc --noEmit` 与 `pnpm test` 确保无破损。
