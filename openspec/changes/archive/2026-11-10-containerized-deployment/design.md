## Context

产品已经具备可运行的 API、ARQ worker 与 React 前端；`docker-compose.yml` 只提供 Postgres 17、Redis 7 与 MinIO，`Justfile` 负责本机开发命令。部署缺口与现有实现直接相关：

- 前端以相对路径 `/api` 访问后端（`useSSE.ts` 默认 `baseUrl = "/api"`），生成的 SDK 也不依赖构建期 API 地址。
- 认证 Cookie 在 `settings.env == "production"` 时设置 `secure=True`（`backend/app/core/security.py`）。
- `Settings.secret_key` 带一个可直接运行的默认值，生产环境没有拦截。
- 文本导出依赖 libvips 的 Pango 渲染与 CJK 字体；缺少字体会出现方框。
- 本地存储根目录是 `backend/storage`，需要独立卷。
- Alembic 从 `settings.database_url` 读取连接串，容器内必须使用服务名而不是 `localhost`。
- ARQ 提供 `arq --check <WorkerSettings>`，但 `WorkerSettings` 尚未配置健康心跳间隔。

## Goals / Non-Goals

**Goals:**

- 一条命令启动完整栈：登录、生成、画布编辑、异步任务、导出、SSE 进度全部可用。
- 构建可复现：依赖来自 `uv.lock` 与 `pnpm-lock.yaml`，基础镜像与工具版本固定。
- 凭据不进入镜像；生产模式拒绝默认密钥。
- 数据在容器重建后保留；迁移先于 API 与 worker 执行。
- 现有本地开发命令保持原样。

**Non-Goals:**

- 不做 Kubernetes、Swarm 或多副本水平扩展。
- 不做 TLS 证书签发与域名托管；文档说明生产需在前置代理或平台上终止 TLS。
- 不发布镜像到 registry，不搭建 CI/CD 流水线。
- 不接入 GPU、本地模型或模型卷；视觉模型全部走云 API。
- 不接入 MinIO/S3 作为默认存储；保留现有 `storage` 基础设施服务。
- 不引入 Prometheus、日志聚合或 APM。

## Decisions

1. **单源反向代理，而不是给前端注入 API 地址。**
   - `web` 容器内的 nginx 同时提供静态资源与 `/api/` 代理，浏览器始终同源。前端无需 `VITE_*` 变量，Cookie 不受跨域限制，SSE 只需在原路径转发。
   - 替代方案：构建时注入 `VITE_API_BASE_URL` 并开放后端 CORS。否决原因：需要维护构建参数、CORS 白名单与 Cookie `SameSite` 组合，且与现有相对路径代码不一致。

2. **用 compose profile 叠加应用服务，不替换现有默认栈。**
   - `migrate`、`api`、`worker`、`web` 标记 `profiles: ["app"]`；不带 profile 的 `docker compose up -d` 仍只启动 Postgres/Redis/MinIO，`just infra-up` 与本地开发完全不受影响。
   - 替代方案：把应用服务加入默认 compose。否决原因：会改变现有开发者的 `infra-up` 行为，并让本地热更新流程误连容器 API。

3. **迁移放在一次性 `migrate` 服务，而不是 API/worker 启动脚本。**
   - `migrate` 使用后端镜像执行 `alembic upgrade head`，成功后退出；`api` 与 `worker` 通过 `depends_on: migrate: condition: service_completed_successfully` 等待。
   - 替代方案：API 启动时执行迁移。否决原因：API 与 worker 会并发执行同一迁移，重试与回滚行为不清楚；一次性服务把失败点集中在一个容器。
   - 重复执行 `alembic upgrade head` 是幂等的，重启栈不会重复建表。

4. **后端镜像同时承载 API 与 worker。**
   - 两者依赖完全一致；通过 compose 的 `command` 区分 `uvicorn` 与 `arq`，避免两份镜像漂移。
   - 镜像内固定 uv 0.7.6（与当前 `uv.lock` 兼容），`uv sync --frozen --no-dev` 安装锁定依赖。
   - 安装 `libvips42` 与 `fonts-noto-cjk`，覆盖 `pyvips` 与导出字体；以非 root 用户运行，`/app/storage` 预创建并授权。

5. **健康检查复用现有信号。**
   - API：`GET /api/health`。
   - worker：`arq --check app.worker.worker.WorkerSettings`，并在 `WorkerSettings` 设置 `health_check_interval = 60`，避免默认 3600 秒导致启动后长时间不健康。
   - web：nginx 本地 `GET /`。
   - 数据库与 Redis 使用镜像自带健康检查，compose 用 `depends_on` 条件阻塞应用启动；不新增应用级 readiness 端点。

6. **生产密钥在配置层拦截。**
   - 在 `Settings` 增加校验：`env == "production"` 且 `secret_key` 等于内置默认值时抛出带字段名的错误。
   - 同时复用现有 Cookie 逻辑：生产环境自动 `Secure`；文档说明非 `localhost` 必须经 HTTPS，否则浏览器不会回传 Cookie。
   - 替代方案：只在文档提醒。否决原因：默认密钥可被公开推测，属于可避免的会话伪造风险。

7. **持久化使用命名卷。**
   - `postgres_data`、`redis_data`、`app_storage_data`；`down -v` 是明确的重置手段并写入文档。
   - MinIO 卷保留但应用默认 `STORAGE_PROVIDER=local`，不参与启动依赖。

8. **版本固定，不追逐 `latest`。**
   - `python:3.13-slim`、`node:22-alpine`、`pnpm@10.0.0`（与 `pnpm-lock.yaml` 的 `lockfileVersion: 9.0` 兼容）、`nginx:1.27-alpine`、`uv 0.7.6`。
   - 基础镜像的小版本在实现时锁定到具体 tag，升级作为独立变更验证。

9. **主机端口可参数化，默认值保持兼容。**
   - `POSTGRES_PORT` 默认 `5432`，`REDIS_PORT` 默认 `6379`，`WEB_PORT` 默认 `3000`，`API_PORT` 默认 `8000`。这样既解决当前 `5432` 与本地 `.env` `5433` 的冲突，也不改变旧默认。

## Risks / Trade-offs

- [镜像体积较大（libvips + CJK 字体）] → 只安装运行时包，构建阶段与运行阶段分离；体积换取导出正确性，属于可接受成本。
- [首次构建依赖网络与镜像仓库] → 文档写明首次构建需要网络；依赖锁定保证后续构建一致。
- [生产模式 `Secure` Cookie 在局域网 HTTP 下不可用] → 文档明确仅 `localhost` 或 HTTPS 可运行 `ENV=production`；本地演示可保持 `ENV=development`。
- [SSE 被代理缓冲] → nginx 对 `/api/` 关闭 `proxy_buffering` 并延长 `proxy_read_timeout`，验收用真实进度流检查增量到达。
- [上传体积被 nginx 拦截] → `client_max_body_size` 高于应用 20MB 上限，验收用 20MB 边界请求。
- [迁移失败导致栈不可用] → `migrate` 独立失败、日志可读，api/worker 不启动；`down` 后可修复重试。
- [默认密钥被带入生产] → 配置层硬失败；`.env.example` 给出 `openssl rand -hex 32` 生成方式。

## Migration Plan

1. 合入代码后先运行 `docker compose config` 与 `docker compose --profile app config`，确认旧默认栈仍只解析基础设施。
2. 构建后端与前端镜像，运行 `docker compose --profile app up -d`；等待 `migrate` 完成与 `api`/`worker`/`web` healthy。
3. 通过 `http://localhost:3000` 完成注册、创建会话、上传、Mock 任务与导出冒烟；有真实 provider 凭据时再跑一次真实生成。
4. 回滚：`docker compose --profile app down` 停止应用服务，基础设施与卷保留；本地 `just dev-*` 流程不受影响。需要重置数据时显式执行 `down -v`。

## Open Questions

无。默认端口、profile 名称、镜像基础版本与迁移方式已按现有代码与 Justfile 约定确定。
