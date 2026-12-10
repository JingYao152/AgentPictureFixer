## Context

See `proposal.md - Why` 与根目录蓝图 `ARCHITECTURE.md` 第一节与第五节。在建立核心数据模型后，系统需要为上层编辑器提供两大支柱：
1. **安全认证与权限隔离**：防止未授权访问会话，保障资产归属隔离。
2. **高效轻量存储管道**：处理大图（≤20MB）上传下载，并生成前端渐进式加载所需的 `blurhash` 占位符。

## Goals / Non-Goals

**Goals:**
- 实现密码安全加盐哈希（`bcrypt`）与 JWT 签发/解析（`pyjwt`），通过安全 `httpOnly` Cookie 传递会话。
- 封装 `StorageService`，支持本地文件系统直接读写、本地 S3 兼容实例（MinIO/RustFS）以及云端（Cloudflare R2 / AWS S3），提供毫秒级预签名 PUT/GET URL 生成。
- 集成 `pyvips` 在图像摄入时以极低内存开销（<10MB）完成尺寸验证、Alpha 通道探测与 `blurhash` 字符串编码。
- 实现编辑会话 API（`/api/sessions`），支持创建会话时自动生成包含初始 `LayerDocument` 的 Revision 0。
- 配置 FastAPI 主入口 (`app/main.py`)，打通基于 OpenAPI 的前端 TypeScript SDK 自动生成流程 (`just gen-api`)。

**Non-Goals:**
- 实现 ARQ 异步后台队列消费逻辑（属于 Milestone 3 异步管道任务）。
- 实现远程 AI 模型（如 BiRefNet、FLUX.1）的调用与轮询（属于 Milestone 3~5 任务）。

## Decisions

### 1. 认证方案：httpOnly Cookie 优于 localStorage Bearer Token
- **Decision**: JWT 访问令牌统一通过设置带有 `httpOnly=True`, `secure=False` (开发环境) / `True` (生产环境), `samesite="lax"` 的 Cookie 传递。
- **Rationale**: 彻底杜绝前端恶意脚本通过 XSS 窃取访问令牌；配合 FastAPI 的 `Request.cookies.get("access_token")` 依赖，前端无需每次手动拦截注入 `Authorization: Bearer` 头部。
- **Alternatives considered**: 本地存储 localStorage（极易受到客户端第三方依赖 XSS 攻击盗取 Token）。

### 2. 图像上传架构：客户端直传预签名 URL (Presigned PUT)
- **Decision**: 客户端通过 `/api/assets/presign-upload` 申请带有效期的 S3 预签名上传链接，由浏览器直接上传至对象存储，上传成功后再触发资产元数据确认。
- **Rationale**: 避免高达 20MB 的多张高清大图流经 FastAPI API 进程，彻底消灭服务器网络 I/O 阻塞与内存峰值消耗，支撑轻量级 2C2G 服务器稳定运行。
- **Alternatives considered**: FastAPI 接收 Multipart 表单后中转上传 S3（极大消耗后端内存与网关带宽）。

### 3. BlurHash 提取选型：pyvips 缩放 + 内存编码
- **Decision**: 利用 `pyvips.Image.new_from_buffer` 快速将图像下采样至 32x32 缩略图，计算 4x3 离散余弦变换系数输出标准 `blurhash` 字符串存入 `assets.blurhash`。
- **Rationale**: `pyvips` 流式处理仅耗时数毫秒、内存占用不到 5MB；前端即可在原图加载完成前直接渲染平滑的高斯模糊占位符，实现原生级的丝滑淡入体验。
- **Alternatives considered**: 前端在 Canvas 中计算（首次加载无占位符，无法提前持久化到数据库）。

## Risks / Trade-offs

- **[Risk]** 本地开发环境未运行 MinIO 时可能导致 S3 客户端报错。
  → **Mitigation**: `StorageService` 针对 `STORAGE_PROVIDER="local"` 提供本地磁盘目录直接映射降级逻辑，在不启动 Docker 时仍能通过本地路径完成完整测试与开发。
- **[Risk]** 跨域携带 Cookie 凭证需要严格配置 CORS。
  → **Mitigation**: FastAPI `CORSMiddleware` 配置 `allow_origins=["http://localhost:5173"]`, `allow_credentials=True`，严禁在 `allow_credentials=True` 时使用通配符 `*`。
