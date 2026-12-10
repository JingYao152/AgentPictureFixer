> **验收状态（2026-11-21）**：26 项任务全部通过。已在 Docker Desktop 上补跑镜像构建、非 root、`nginx -t`、迁移幂等、容器健康、SSE 增量、重启与 down/up 持久化、浏览器 E2E 与故障注入。MinIO 官方镜像已被上游删除，按决定移除未使用的 `storage` 服务并同步主 spec；`just up` 与 `just infra-up` 已恢复。详见 `tasks.md`。

## Why

当前仓库只能通过 `just dev-backend` + `just dev-frontend` 配合本机 Postgres/Redis 运行。仓库没有 Dockerfile，`docker-compose.yml` 只包含基础设施；换一台机器部署需要手工安装 Python 3.13、uv、libvips、CJK 字体、Node 与 pnpm，再手工执行 Alembic 迁移。由此产生三类问题：

- 无法一键交付可登录、可生成、可导出的完整环境，演示与验收依赖开发者本机状态。
- 字体、libvips、迁移顺序、主机端口（`5432` 与本地 `.env` 的 `5433`）等差异只在部署时暴露。
- 生产安全属性（非默认 `SECRET_KEY`、`Secure` Cookie）没有部署路径承载。

本变更补齐容器化交付层，不改变现有本地开发工作流与产品行为。

## What Changes

- 新增 `backend/Dockerfile`：Python 3.13 + 固定版本 uv，安装 libvips 与 CJK 字体，非 root 运行，同一镜像支持 API 与 ARQ worker 两种启动命令。
- 新增 `frontend/Dockerfile` 与 `frontend/nginx.conf`：多阶段构建静态资源，nginx 提供 SPA fallback、`/api` 反向代理、SSE 流式转发与上传体积上限。
- `docker-compose.yml` 新增 `app` profile：`migrate`、`api`、`worker`、`web`；默认 `docker compose up -d` 仍只启动基础设施。
- 启动顺序固定为 Postgres/Redis healthy → `migrate` 成功退出 → `api`/`worker` healthy → `web`。
- 本地对象存储、Postgres、Redis 使用命名卷持久化；镜像重建与 `down` 不丢数据。
- 新增根 `.env.example`；`ENV=production` 且 `SECRET_KEY` 为内置默认值时应用拒绝启动；生产 Cookie 保持 `Secure`。
- ARQ worker 增加 60 秒健康心跳，供 `arq --check` 使用。
- `Justfile` 增加 `up`、`down`、`logs`、`ps`；`infra-up`、`dev-*` 语义不变。
- 新增 `docs/deployment.md`：快速开始、环境变量、迁移与回滚、健康检查、日志、TLS 要求、仅云模型说明。

## Capabilities

### New Capabilities

- `deployment`: 生产镜像、全栈 compose profile、配置与密钥、持久化、健康检查与迁移、反向代理与 SSE、部署文档、开发工作流保持。

### Modified Capabilities

无。现有 `workspace-scaffold` 的本地开发约束保持不变。

## Impact

- 新增：`backend/Dockerfile`、`backend/.dockerignore`、`frontend/Dockerfile`、`frontend/nginx.conf`、`frontend/.dockerignore`、`.env.example`、`docs/deployment.md`
- 修改：`docker-compose.yml`、`Justfile`、`backend/app/core/config.py`（生产密钥校验）、`backend/app/worker/worker.py`（健康心跳）
- 不涉及：API schema、数据库迁移、前端产品行为、现有测试入口
- 外部依赖：Docker Engine 与 Compose；构建阶段需要访问 PyPI、npm 与基础镜像仓库
