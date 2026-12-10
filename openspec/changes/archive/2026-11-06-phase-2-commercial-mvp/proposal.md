## Why

当前 `AgentPictureFixer` MVP 已打通基础单步生图异步流与 WebGL 画布渲染，但存在 7 大核心断点：单页面强耦合无路由体系、认证仅支持单薄的账密形式缺乏邮箱验证码与 OAuth2/OIDC SSO、缺乏本地图片上传入口、底部 Agent 栏被硬编码为单步生图未接入多步规划器与确认卡片、前端画布同步变换刷新即丢失且 Worker 异步工具大多未真正落盘、导出与笔刷分割未在前端真正打通。

为了将系统从“MVP 骨架验证”演进为“商业级可交付产品”，需要依照 Phase 2 技术设计规范实施全链路升级，提供安全完备的身份体系、清晰的多页面工作台与编辑器架构，并实现端到端闭环的功能体验。

## What Changes

- **邮件验证码、密码重置与 SSO (OAuth2 / OIDC) 统一身份体系**：
  - 数据库 `users` 模型扩充（`password_hash` 可空、新增 `OAuthAccount` 关联表、迁移 `0003_auth_sso_and_verification.py`）。
  - 基于 Redis TTL 与可插拔邮件服务（`console` / `smtp` / `resend`）实现 6 位邮箱验证码校验与防刷流控。
  - 实现通用 OAuth2/OIDC SSO 流程（Google / GitHub / OIDC 授权、回调及账号自动合并）。
  - 提供 `/send-code`、`/register`、`/login/otp`、`/password/reset`、`/sso/*`、`/me (PATCH)` 接口。
- **本地图片上传与会话生命周期接口补全**：
  - 新增 `POST /api/assets/upload`（`multipart/form-data`），自动提取元数据与 blurhash。
  - 新增 `PATCH /api/sessions/{id}`（支持重命名及持久化前端提交的 `LayerDocument` 快照并创建新 `Revision`）与 `DELETE /api/sessions/{id}`。
- **前端页面分离与路由架构重构**：
  - 引入 `react-router`，建立 `AuthGuard` 与 `GuestGuard` 两层路由守卫。
  - 分离构建 4 大独立视图：`/login`（Apple 风格毛玻璃认证中心）、`/workspace`（创作台与项目管理大厅）、`/editor/:sessionId`（解耦的专业画布编辑器）、`/settings`（账户与安全中心）。
- **灵动岛 AgentBar 多步规划与确认卡片联动**：
  - 将 `AgentBar` 接入 `POST /api/sessions/{id}/plans`，单步自动执行，多步指令弹窗展开 `<PlanReviewCard />` 并调用 `/plans/{id}/confirm`。
- **Worker 全套异步视觉工具与真实导出打通**：
  - 补齐 `worker.py` 中 `remove_background`、`decompose_layers`、`inpaint`、`relight`、`upscale` 的执行与 `Revision` 图层落盘。
  - 前端导出对话框切换为调用后端真实 `POST /api/sessions/{id}/export` 及 `export-batch` 二进制流下载。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `auth-and-storage`: 扩充用户身份认证（邮箱验证码、重置密码、OAuth2/OIDC SSO）、本地资产上传 (`POST /api/assets/upload`) 及会话更新/删除 (`PATCH/DELETE /api/sessions/{id}`)。
- `workspace-scaffold`: 重构为多页面路由架构 (`react-router`)，分离认证页、工作台大厅、独立编辑器与设置页，并配置路由守卫。
- `async-pipeline-and-provider`: 补齐 Worker 全套异步视觉工具执行与 Revision 持久化，支持前端图层变换与历史版本同步。
- `tool-registry-and-dag-planner`: 灵动岛 AgentBar 接入 `POST /api/sessions/{id}/plans`，复合任务触发 PlanReviewCard 拓扑审查与确认执行。
- `cloud-models-sam-and-export`: 导出模态框对接真实后端 `pyvips` 单图与批量 ZIP 导出流，挂载笔刷交互式分割。

## Impact

- **后端模型与数据库**：修改 `User` 模型，新增 `OAuthAccount` 表，添加 Alembic 迁移脚本 `0003_auth_sso_and_verification.py`。
- **API 契约**：扩展 `auth.py` 与 `sessions.py`，更新 Pydantic Schemas 并重新生成前端 OpenAPI SDK (`pnpm gen:api`)。
- **依赖更新**：后端增加 `aiosmtplib`（可选 SMTP 发送）；前端增加 `react-router`。
- **前端代码解耦**：将原有臃肿的 `App.tsx` 拆分为路由壳，原编辑器逻辑迁移到 `pages/editor/StudioEditorPage.tsx`。
