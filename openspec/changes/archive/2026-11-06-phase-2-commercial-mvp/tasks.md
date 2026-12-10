## 1. 后端邮件验证码、密码重置与 SSO 认证体系 (Phase 2.1)

- [x] 1.1 扩展 `backend/app/models/user.py`（放宽 `password_hash` 可空，增加 `OAuthAccount` 模型与外键关联），并编写 Alembic 迁移脚本 `0003_auth_sso_and_verification.py`；运行 `cd backend && uv run alembic upgrade head && uv run pyright` 验证数据库迁移与强类型检查。
- [x] 1.2 实现 `backend/app/services/email_svc.py`，支持 `ConsoleEmailSender`、`SmtpEmailSender` 与 `ResendHttpEmailSender`，并在 Redis 中实现 6 位验证码 TTL 存储、60s 冷却与防刷限流；运行 `cd backend && uv run pytest tests/test_auth.py` 验证验证码生成、发送与校验。
- [x] 1.3 实现 `backend/app/services/sso_svc.py`，基于 `httpx` 实现 Google、GitHub 及 OIDC 的授权 URL 生成、Redis `state` 防伪校验、Token 换取与账号自动关联逻辑；运行 `cd backend && uv run pytest tests/test_auth.py` 验证 SSO 回调与账号合并分支。
- [x] 1.4 扩展 `backend/app/schemas/auth.py` 与 `backend/app/api/auth.py`，实现 `/send-code`、`/register`、`/login/otp`、`/password/reset`、`/sso/providers`、`/sso/{provider}/authorize`、`/sso/{provider}/callback` 与 `/me (PATCH)`；运行 `cd backend && uv run pytest tests/test_auth.py && uv run pyright` 验证认证端点行为。

## 2. 资产上传、会话持久化与 Worker 工具补全 (Phase 2.2)

- [x] 2.1 在 `backend/app/api/sessions.py` 中新增 `POST /api/assets/upload`（基于 `pyvips` 提取尺寸、透明度与 blurhash 并写入存储与数据库），并新增 `PATCH /api/sessions/{session_id}`（支持改名与提交 LayerDocument 快照生成新 Revision）与 `DELETE /api/sessions/{session_id}`；运行 `cd backend && uv run pytest tests/test_sessions.py` 验证上传、快照持久化与删除。
- [x] 2.2 完善 `backend/app/worker/worker.py` 中 `remove_background`、`decompose_layers`、`erase_selection`、`replace_selection`、`replace_background` 与 `outpaint_and_upscale` 的执行与 Revision 图层落盘；运行 `cd backend && uv run pytest tests/test_worker.py` 验证各异步工具执行与事件广播。
- [x] 2.3 运行 OpenAPI 同步脚本生成最新前端 TypeScript SDK；运行 `just gen-api && cd frontend && pnpm tsc --noEmit` 验证契约同步无类型报错。

## 3. 前端多路由解耦与四大页面分离 (Phase 2.3)

- [x] 3.1 前端安装 `react-router` 并配置路由树拓扑，实现 `AuthGuard.tsx` 与 `GuestGuard.tsx` 路由守卫；运行 `cd frontend && pnpm tsc --noEmit` 验证路由类型定义。
- [x] 3.2 开发 `pages/auth/AuthPage.tsx`，集成密码登录、验证码免密登录、注册、密码重置、`OtpInput.tsx` 与 `SSOButtons.tsx`；运行 `cd frontend && pnpm tsc --noEmit && pnpm test` 验证认证中心交互。
- [x] 3.3 开发 `pages/workspace/WorkspacePage.tsx`，包含顶部快速生图栏、本地图片拖拽上传卡片 `UploadDropzone.tsx` 与历史修图工程网格 `SessionCard.tsx`；运行 `cd frontend && pnpm tsc --noEmit` 验证工作台组件渲染。
- [x] 3.4 开发 `pages/settings/SettingsPage.tsx`，支持个人资料修改、关联 SSO 渠道展示、密码设置/修改与退出登录；运行 `cd frontend && pnpm tsc --noEmit` 验证设置页逻辑。

## 4. 画布编辑器页面解耦与端到端闭环 (Phase 2.4)

- [x] 4.1 将原 `App.tsx` 净化为纯路由顶层容器，将编辑器逻辑解耦至 `pages/editor/StudioEditorPage.tsx` 并通过 `:sessionId` 路由参数驱动加载；运行 `cd frontend && pnpm tsc --noEmit && pnpm test` 验证编辑器挂载。
- [x] 4.2 在 `useDocumentHistory.ts` 中实现 500ms 防抖同步机制，将前端调色和图层变换通过 `PATCH /api/sessions/{sessionId}` 持久化到后端生成新 Revision；运行 `cd frontend && pnpm tsc --noEmit` 验证防抖持久化。
- [x] 4.3 将灵动岛 `AgentBar` 接入 `POST /api/sessions/{sessionId}/plans`，复合任务触发 `<PlanReviewCard />` 审查与一键确认；将 `ExportModal.tsx` 接入后端真实 `POST /api/sessions/{id}/export` 及 `export-batch` 二进制流下载；运行 `cd frontend && pnpm tsc --noEmit` 验证计划与导出联动。
- [x] 4.4 全链路质量与回归验收：运行后端与前端格式化、强类型检查及全量自动化测试；运行 `cd backend && uv run ruff check . && uv run pyright && uv run pytest && cd ../frontend && pnpm biome check src && pnpm tsc --noEmit && pnpm test` 确保全栈零警告通过。
