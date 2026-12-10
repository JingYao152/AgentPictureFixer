## Why

在完成核心数据模型（`m1-core-data-models`）之后，Milestone 1 的下一个关键步骤是打通对象存储抽象与安全认证骨架。修图工作台需要安全地上传、下载和引用高分辨率原图与遮罩文件，支持本地磁盘与生产级 S3/Cloudflare R2（免出网流量费）灵活切换；同时需要基于 JWT httpOnly Cookie 提供用户会话管理，为前端编辑器提供会话创建与历史加载端点，并打通 OpenAPI 到前端 TypeScript SDK 的自动化生成流程。

## What Changes

1. **安全与认证模块 (`backend/app/core/security.py`, `backend/app/api/auth.py`)**：
   - 使用 `bcrypt` 实现密码哈希加盐与安全比对。
   - 使用 `pyjwt` 签发与验证 HS256 JWT Token，采用安全 `httpOnly` Cookie 传递会话。
   - 实现 FastAPI 认证依赖 `get_current_user`，提供注册 (`/api/auth/register`)、登录 (`/api/auth/login`)、登出 (`/api/auth/logout`) 和当前用户信息 (`/api/auth/me`) 路由。
2. **多后端存储抽象服务 (`backend/app/services/storage_svc.py`)**：
   - 封装抽象存储接口，支持本地文件系统直接映射、轻量级 MinIO/RustFS 以及生产级 Cloudflare R2 / AWS S3。
   - 实现预签名上传 URL（Presigned PUT）与下载 URL（Presigned GET）生成逻辑。
   - 集成 `pyvips` 生成轻量级低开销缩略图与高斯模糊渐进占位符（`blurhash`）。
3. **编辑会话管理路由 (`backend/app/api/sessions.py`)**：
   - 创建新编辑会话（初始化 Revision 0 并将 `LayerDocument` 写入 JSONB）。
   - 获取会话列表与会话详情（包含当前激活修订号的文档树快照）。
4. **FastAPI 全局应用装配与 OpenAPI 生成 (`backend/app/main.py`)**：
   - 挂载路由、配置 CORS（允许前端 `localhost:5173` 带 Cookie 凭证跨域）。
   - 配置 OpenAPI 导出脚本，支持前端运行 `pnpm gen:api` 自动生成 TypeScript SDK。

## Capabilities

### New Capabilities
- `auth-and-storage`: 负责用户安全认证（JWT httpOnly Cookie）、跨云多后端对象存储抽象（预签名 URL 与 BlurHash 生成），以及画布会话生命周期管理 API。

### Modified Capabilities
<!-- None -->

## Impact

- **API 接口**：新增 `/api/auth/*` 与 `/api/sessions/*` 端点。
- **依赖调用**：引入 `aioboto3` 用于 S3 交互，`pyvips` 用于资产元数据与 BlurHash 提取。
- **前端工具链**：前端可通过 `pnpm gen:api` 自动生成强类型 API 客户端与数据接口定义。
