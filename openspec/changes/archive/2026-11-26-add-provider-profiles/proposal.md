## Why

当前 provider 配置是一张扁平列表：要切换“便宜够用”和“付费高效”，必须手工改 `CLOUD_PROVIDERS` JSON、补/删 Key、重启服务，容易配错，也无法在能力报告里看出当前跑的是哪套。参考编程导航原项目后确认：本地 CV + 单厂商编辑可以覆盖大部分非生图任务，成本远低于全量 fal；但质量与专用模型有差距。产品需要把这两种取舍做成两套可切换的预设，而不是让每个部署者自己拼配置。

## What Changes

- 新增 `PROVIDER_PROFILE` 配置，取值 `budget` / `performance` / `custom`（默认 `custom`，保持现有行为）。
- **budget（便宜够用）**：
  - 生图：NVIDIA（复用现有 `nvidia-genai`）。
  - 重绘、放大：DashScope `qwen-image-edit-max`（新增 `dashscope` 协议；需要 `DASHSCOPE_API_KEY`）。
  - 抠图、分割、OCR、拆层：本地 CV（rembg u2net、rembg SAM ONNX、RapidOCR、OpenCV inpaint；新增 `local-cv` 协议）。
  - 重打光：本地 Pillow 调色（不是 AI 重打光）。
  - 规划：本机 Magpie（复用现有 `OPENAI_*`）。
- **performance（付费高效）**：
  - 生图：NVIDIA。
  - 全部非生图：fal（BiRefNet、SAM 3、OCR、FLUX Fill、IC-Light、ESRGAN；复用现有 `fal` 协议）。
  - 规划：本机 Magpie。
- `PROVIDER_PROFILE` 只决定预设的非生图 provider 集合；生图仍由 `CLOUD_PROVIDERS` 决定，`CLOUD_PROVIDERS` 中显式声明的 provider 继续按 priority 参与路由，便于局部覆盖。
- 能力报告新增 `profile` 字段，并继续逐任务报告 provider 与是否解析到 mock；前端能力徽章显示当前 profile。
- 新增两个适配器：`LocalCVAdapter`（`local-cv`）与 `DashScopeAdapter`（`dashscope`）；本地依赖放进可选 `cv` extra，缺失时该 provider 被跳过而不是启动失败。
- 不改变 25 个 ToolSpec、`LayerDocument`、API 路由与 SSE 事件契约；不新增数据库迁移。
- 非目标：不做运行时 UI 切换（先用环境变量/部署配置）；不做两套 profile 的自动质量对比；budget 档不接 fal，performance 档不接 DashScope。

## Capabilities

### New Capabilities

无新增能力；两套 profile 是现有 provider 路由的配置预设。

### Modified Capabilities

- `provider-registry`: 新增“Provider profiles”要求，规定 `budget` / `performance` / `custom` 的选择、各 profile 的默认任务覆盖、能力报告中的 profile 字段，以及 profile 切换不改变工具/API 契约。

## Impact

- 配置：`backend/app/core/config.py`（`PROVIDER_PROFILE`、profile 预设、DashScope 变量）、`backend/.env.example`
- Provider：`backend/app/providers/adapters.py`（新协议注册）、新增 `local_cv_adapter.py`、`dashscope_adapter.py`、`cloud_provider.py`（能力报告 profile）
- Schema/前端：provider capability schema 增加 `profile`；`ProviderCapabilityBadge` 显示 profile
- 依赖：`backend/pyproject.toml` 新增可选 `cv` extra（`rembg`、`onnxruntime`、`rapidocr-onnxruntime`、`opencv-python-headless`、`Pillow`）
- 测试：profile 选择单测、两个适配器单测、budget/performance 的 live 测试
- 不涉及：数据库迁移、ToolSpec 参数语义、现有 API/SSE 契约
