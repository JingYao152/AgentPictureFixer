## Context

See `proposal.md` — Why. 当前装配方式：

- `Settings.image_providers()` 返回 `CLOUD_PROVIDERS` 加 legacy `openai_*` 条目；`build_adapters()` 按 `protocol` 构造 `openai` / `nvidia-genai` / `fal` 适配器；`CloudAPIProvider` 按 priority 逐任务路由，`vision_provider_mode` 决定失败后是否回退 Mock。
- 能力报告 `GET /api/providers/capabilities` 逐任务返回 provider 列表与 `resolves_to_mock`，不含凭据。
- 参考项目 `yuyuanweb/ai-picture-editor` 的 budget 组合：DashScope 图像编辑 + 本地 rembg/SAM/RapidOCR + Pillow/OpenCV；其 `DashScopeImageProvider.edit()` 走同步 multimodal 接口，整图编辑后由客户端按遮罩合成。

## Goals / Non-Goals

**Goals:**

- 一个 `PROVIDER_PROFILE` 开关切换两套完整方案，不要求部署者手改 provider JSON。
- budget 档在只新增 `DASHSCOPE_API_KEY` 的前提下覆盖全部 8 个视觉任务；抠图/分割/OCR/拆层零调用费。
- performance 档复用现有 fal 适配器，覆盖全部非生图任务。
- 能力报告能看出当前 profile 与逐任务真实/Mock 状态；工具、API、SSE、`LayerDocument` 契约不变。

**Non-Goals:**

- 不做运行时 UI 切换；切换 profile 需要改环境变量并重启。
- 不做两套 profile 的自动质量对比或自动降级（budget 不会在 DashScope 失败时自动切 performance）。
- budget 档不接 fal，performance 档不接 DashScope。
- 不新增 ToolSpec、不改数据库、不改前端画布逻辑。

## Decisions

### 1. 用 `PROVIDER_PROFILE` 预设，默认 `custom`

`Settings.provider_profile: Literal["budget", "performance", "custom"] = "custom"`。`custom` 不注入任何预设，完全保持现有 `CLOUD_PROVIDERS` 行为；budget/performance 在 `CLOUD_PROVIDERS` 之外追加预设 provider。

备选：两套 `.env` 文件手工切换——无法在能力报告里体现 profile，也容易漏配；运行时 API 切换——需要重建 adapter 与信号量缓存，风险高于收益。

### 2. 两套 profile 的任务覆盖

| 任务 | budget | performance |
| --- | --- | --- |
| `generate` | NVIDIA `nvidia-genai` | NVIDIA `nvidia-genai` |
| `remove_background` | 本地 rembg u2net | fal `fal-ai/birefnet` |
| `segment` | 本地 rembg SAM ONNX（`sam_quant=True`） | fal `fal-ai/sam-3/image` |
| `ocr` | 本地 RapidOCR ONNX | fal OCR（`florence-2-large/ocr-with-region`） |
| `inpaint` | DashScope `qwen-image-edit-max` + 客户端遮罩合成 | fal `fal-ai/flux-pro/v1/fill` |
| `relight` | 本地 Pillow 调色（非 AI） | fal `fal-ai/iclight-v2` |
| `upscale` | DashScope `qwen-image-edit-max` 提示词放大，最大边 2048 | fal `fal-ai/esrgan` |
| `decompose_layers` | 本地 rembg + OpenCV Telea + RapidOCR | fal BiRefNet + FLUX Fill |
| `planner` | 本机 Magpie（独立配置） | 本机 Magpie（独立配置） |

budget 的 `inpaint`/`upscale` 需要 `DASHSCOPE_API_KEY`；缺失时这两个任务在 hybrid 下解析到 Mock，服务仍可启动。budget 的本地 CV 依赖缺失时同理。

### 3. 新增 `local-cv` 与 `dashscope` 两个协议

- `ProviderConfig.protocol` 增加 `"local-cv"` 与 `"dashscope"`。
- `build_adapters()` 映射到 `LocalCVAdapter` / `DashScopeAdapter`；`local-cv` 永远视为本地端点，不要求凭据；`dashscope` 非 loopback 时必须配置 `api_key`，否则跳过。
- `LocalCVAdapter` 实现 `remove_background`、`segment`、`ocr`、`decompose_layers`、`relight`；`generate`/`inpaint`/`upscale` 抛 `AdapterError`。本地依赖用函数内 import，缺失时 `build_adapters()` 记录安全日志并跳过该 provider，不阻塞启动。
- `DashScopeAdapter` 实现 `inpaint`、`upscale`；其余任务抛 `AdapterError`。请求形状复用参考项目：`POST {base_url}/api/v1/services/aigc/multimodal-generation/generation`，body 为 `{model, input.messages[{role, content:[{image: dataURI}, {text: prompt}]}], parameters:{n, watermark:false, size?}}`，同步等待，超时 180s；结果从 `output.choices[].message.content[].image` 下载为 bytes。
- `inpaint`：整图编辑后按 mask 只贴回选区；mask 先做 2–3px 羽化，减少接缝。`upscale`：编辑提示词放大后 resize 到目标尺寸，最大边 2048。

### 4. 预设与显式配置的优先级

`image_providers()` 返回 `profile_presets[profile] + cloud_providers`，按 `name` 去重：显式 `CLOUD_PROVIDERS` 条目覆盖同名预设；其余条目全部参与 priority 排序。这样部署者可以用一条显式 provider 覆盖某个任务，而不必放弃整个 profile。

### 5. 能力报告增加 `profile`

`GET /api/providers/capabilities` 响应增加 `profile: "budget" | "performance" | "custom"`；`tasks` 行结构不变。前端 `ProviderCapabilityBadge` 显示 profile 标签（i18n 新增 `provider.profile.budget` / `performance` / `custom`）。schema 变更后运行 `pnpm gen:api`。

### 6. 依赖与模型缓存

`backend/pyproject.toml` 增加可选 `cv` extra：`rembg`、`onnxruntime`、`rapidocr-onnxruntime`、`opencv-python-headless`、`Pillow`。`rembg` 首次使用会下载 u2net/SAM 权重到 `~/.u2net`；RapidOCR 权重缓存到 `~/.cache/rapidocr`。部署文档写明预热方式；测试环境可用 `MATTING_PROVIDER` 风格的跳过逻辑，但本项目以“依赖缺失即跳过 provider”为准。

## Risks / Trade-offs

- **本地 CV 依赖体积大、CPU 推理慢** → 可选 extra；lazy import；给 `remove_background`/`segment`/`ocr` 120s、`decompose_layers` 300s 的 task timeout；部署时预热模型。
- **budget 的 inpaint/upscale/relight 质量低于 fal** → 这是有意的取舍；文档明确 budget 适合测试/演示，performance 适合交付质量。
- **DashScope 中国区 endpoint 的延迟/可用性** → `base_url` 可配置；180s 超时；失败按 hybrid 回退 Mock。
- **profile 切换需要重启** → 文档写明；不做运行时切换，避免 adapter/信号量缓存不一致。
- **能力报告 schema 变更** → 只加字段，属于向后兼容；仍运行 `pnpm gen:api` 并更新前端类型。
- **DashScope 结果 URL 24h 过期** → adapter 收到响应后立即下载为 bytes，不把 URL 写入文档。
- **本地 inpaint 合成接缝** → mask 羽化；如仍有明显接缝，budget 档可改用整图替换（更简单但会改动选区外像素），由实现时按视觉效果选择。

## Migration Plan

1. `backend/.env` 增加 `PROVIDER_PROFILE=custom`（默认，保持现状）；budget 部署另加 `DASHSCOPE_API_KEY`。
2. budget 部署安装本地依赖：`cd backend && uv sync --extra cv`，并预热 rembg/RapidOCR 模型。
3. 切换：`PROVIDER_PROFILE=budget` 或 `performance`，重启 API 与 worker。
4. 验证：`GET /api/providers/capabilities` 返回对应 `profile`，逐任务 provider 符合上表；跑 `REAL_PROVIDER_SMOKE=1` 的 live 测试。
5. 回滚：`PROVIDER_PROFILE=custom` 或删除该变量，重启即可；无数据库迁移。

## Open Questions

- 是否需要在后续变更中加运行时 UI 切换——当前只做配置切换，避免运行时重建 adapter。
- 是否在 Docker 镜像中预装 `cv` extra 与模型权重——属于部署变更，另行评估。
