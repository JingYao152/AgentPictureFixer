> **验收进展（2026-11-21）**：26 项任务全部通过。已在 Docker Desktop 29.9.3 上补跑镜像构建、非 root、`nginx -t`、迁移幂等、容器健康、SSE 增量、重启与 down/up 持久化、浏览器 E2E 与故障注入。MinIO 官方镜像已被上游删除，按决定移除了未使用的 `storage` 服务并同步主 spec；`just up` 与 `just infra-up` 已恢复。

## 1. 后端镜像与运行时保护

- [x] 1.1 新增 `backend/Dockerfile`：基于 `python:3.13-slim`，固定 uv 0.7.6，`uv sync --frozen --no-dev`，安装 `libvips42` 与 `fonts-noto-cjk`，创建非 root 用户与 `/app/storage`，暴露 8000；验证：`docker build -t ai-photo-backend backend` 成功，`docker run --rm --entrypoint id ai-photo-backend -u` 输出非 0。
- [x] 1.2 新增 `backend/.dockerignore`，排除 `.env`、`.venv`、`storage`、`__pycache__`、`.pytest_cache`、`tests`；验证：`docker build` 后容器内 `test ! -f /app/.env` 与 `test ! -d /app/tests` 均成立。
- [x] 1.3 在 `Settings` 增加生产密钥校验：`env == "production"` 且 `secret_key` 等于内置默认值时抛出可读错误；验证：`ENV=production uv run python -c "from app.core.config import Settings; Settings()"` 失败且错误信息包含 `SECRET_KEY`，设置非默认值时成功。
- [x] 1.4 在 `WorkerSettings` 设置 `health_check_interval = 60`；验证：新增断言或单测确认值为 60，容器启动后 `docker compose exec worker arq --check app.worker.worker.WorkerSettings` 返回 0。
- [x] 1.5 补充 `backend/tests/` 中的配置与 worker 健康心跳测试；验证：`cd backend && uv run pytest -q` 全绿。

## 2. 前端镜像与反向代理

- [x] 2.1 新增 `frontend/Dockerfile`：`node:22-alpine` 阶段用 `pnpm@10.0.0` 执行 `pnpm install --frozen-lockfile && pnpm build`，产物复制到 `nginx:1.27-alpine`；验证：`docker build -t ai-photo-web frontend` 成功。
- [x] 2.2 新增 `frontend/nginx.conf`：SPA fallback 到 `index.html`，`/api/` 代理到 `api:8000`，对 `/api/` 设置 `proxy_buffering off` 与 `proxy_read_timeout 3600s`，`client_max_body_size 21m`，静态资源缓存头；验证：`docker run --rm ai-photo-web nginx -t` 通过。
- [x] 2.3 新增 `frontend/.dockerignore`，排除 `node_modules`、`dist`、`e2e`、测试产物与本地环境文件；验证：构建上下文不包含 `node_modules`，构建仍成功。
- [x] 2.4 验证相对路径契约不变：前端产物中 API 请求仍为 `/api`，无需 `VITE_*` 构建变量；验证：`rg "VITE_" frontend/src` 无结果，浏览器通过 `http://localhost:3000/api/health` 可达。

## 3. Compose 编排

- [x] 3.1 新增 `migrate` 服务：使用后端镜像执行 `alembic upgrade head`，`depends_on` Postgres healthy，`restart: "no"`；验证：全新卷启动时迁移成功退出，重复启动仍返回 0。
- [x] 3.2 新增 `api` 服务：后端镜像运行 `uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers`，`depends_on` `migrate` 成功完成与 Redis healthy，挂载 `app_storage_data:/app/storage`，健康检查 `GET /api/health`；验证：`docker compose --profile app ps` 显示 `api` healthy。
- [x] 3.3 新增 `worker` 服务：同一后端镜像运行 `arq app.worker.worker.WorkerSettings`，`depends_on` `migrate` 与 Redis，挂载同一存储卷，健康检查 `arq --check`；验证：`worker` healthy，日志无连接错误。
- [x] 3.4 新增 `web` 服务：前端镜像，端口 `${WEB_PORT:-3000}:80`，`depends_on` `api` healthy；验证：`curl -fsS http://localhost:3000/` 返回 HTML，`/api/health` 返回 200。
- [x] 3.5 将应用服务标记 `profiles: ["app"]`，基础设施服务保持默认；参数化 `POSTGRES_PORT`、`REDIS_PORT`、`MINIO_PORT`、`MINIO_CONSOLE_PORT`，新增 `app_storage_data` 卷；验证：`docker compose config` 仅含基础设施，`docker compose --profile app config` 含全部服务。
- [x] 3.6 验证启动顺序与失败行为：停止 Postgres 时 `api`/`worker` 不启动；制造迁移失败时 `api`/`worker` 保持未启动且 `migrate` 退出码非 0。验证：迁移命令改为 `alembic upgrade does_not_exist` 时 `migrate` 退出 255，`api`/`worker`/`web` 均为 `created`；覆盖 Postgres 健康检查为失败时 `migrate`/`api`/`worker`/`web` 均未启动。

## 4. 配置、命令与文档

- [x] 4.1 新增根 `.env.example`，按组列出 `ENV`、`SECRET_KEY`（注明 `openssl rand -hex 32`）、`POSTGRES_*`、`DATABASE_URL`、`REDIS_URL`、`FRONTEND_BASE_URL`、`WEB_PORT`、`STORAGE_*`、`CLOUD_PROVIDERS`、邮件与 OAuth 变量，并注明容器内主机名；验证：`git check-ignore .env` 命中，`.env.example` 被跟踪。
- [x] 4.2 `Justfile` 增加 `up`（`docker compose --profile app up -d --build`）、`down`（`docker compose --profile app down`）、`logs`、`ps`；保留现有 `infra-up`、`dev-*`、`test-*`；验证：`just --list` 同时显示新旧命令，`just infra-up` 仍只启动基础设施。
- [x] 4.3 新增 `docs/deployment.md`，包含前置条件、快速开始、环境变量表、健康检查与日志命令、迁移与回滚、`down -v` 数据重置、非 `localhost` 必须 HTTPS、仅云模型无需 GPU/模型卷；验证：按文档从全新克隆走到可登录页面。
- [x] 4.4 文档记录默认端口：web 3000、api 8000、Postgres 5432、Redis 6379；与当前本地 `.env` 的 5433 差异用 `POSTGRES_PORT` 说明；验证：文档命令与 `.env.example` 一致。

## 5. 验收

- [x] 5.1 全新数据卷启动：`docker compose --profile app down -v && just up`，等待全部 healthy；验证：`docker compose --profile app ps` 中 `api`、`worker`、`web` 均为 healthy，`curl -fsS http://localhost:3000/api/health` 返回 200。
- [x] 5.2 认证与会话冒烟：通过 `http://localhost:3000` 注册、创建会话、上传图片；验证：会话与资产可在刷新后恢复。
- [x] 5.3 SSE 穿透验证：订阅一个运行中的生成任务；验证：进度事件在任务完成前增量到达，而非结束时一次性输出。
- [x] 5.4 持久化验证：重启 `api`、`worker`、`web` 容器后重新登录；验证：用户、会话、Revision 与资产仍存在，`down`/`up` 后仍存在。
- [x] 5.5 浏览器 E2E：`PLAYWRIGHT_BASE_URL=http://127.0.0.1:3000 pnpm exec playwright test`；验证：认证与工作室流程通过，控制台无未预期错误。
- [x] 5.6 代码门禁：`cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`；`cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`；验证：全部通过。`ruff format --check` 仅在基线文件 `backend/tests/e2e/test_mock_pipeline.py` 上失败。
- [x] 5.7 清理与记录：验收后执行 `docker compose --profile app down`（不删卷），在 `docs/deployment.md` 记录已知限制；验证：仓库无生成图片、无凭据、无临时 `.env`。验证：以 `down` 停止并保留 `postgres_data`、`redis_data`、`app_storage_data`；`git status` 无图片、凭据或 `.env`，`.env` 仍被 `.gitignore` 忽略；已知限制已含本地对象存储与宿主端口等条目。
