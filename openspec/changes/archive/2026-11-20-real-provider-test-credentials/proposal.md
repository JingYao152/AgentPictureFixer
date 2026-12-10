## Why

当前真实链路只覆盖 NVIDIA 生图：`backend/.env` 里只有 `nvidia` 一个 provider，非生图任务（抠图、分割、OCR、重绘、重打光、放大、拆层）没有真实 provider，`hybrid` 模式下会静默回退 Mock；Agent 规划默认指向本机 Magpie 代理。要完成"真实测试"，必须先明确需要注册哪些厂商的 API Key，并把它们落到可复现的配置与 live 测试入口。

## What Changes

需要注册的真实 Key（按优先级）：

| 优先级 | 厂商 | 用途 | 覆盖任务 | 现状 |
| --- | --- | --- | --- | --- |
| 必需 | NVIDIA（build.nvidia.com） | 文生图，FLUX.1 dev | `generate` | `.env` 已配置 `nvapi-...` |
| 暂缓 | fal.ai | 非生图视觉任务 | `remove_background`、`segment`、`decompose_layers`、`ocr`、`inpaint`、`relight`、`upscale` | 最低充值 $10；先用 Mock，充值后接入 |
| 必需（规划） | 本机 Magpie 代理（已有配额） | Agent 规划 | `planner` | `PLANNER_MODEL=antigravity/gemini-3.8-flash` 或 `opendesign/deepseek-v4.1-flash`，无需新 Key |
| 可选 | Cloudflare R2 / AWS S3 | 对象存储 | 存储 | 默认 `local`，无需 Key |
| 可选 | Resend | 验证邮件 | 邮件 | 默认 `console`，无需 Key |
| 可选 | Google / GitHub OAuth | 第三方登录 | 认证 | 未配置，本地账号密码可用 |

OpenRouter 的 Image API（`POST /api/v1/images`）只覆盖生成、图生图、`markup` 局部编辑和透明背景，不覆盖分割、OCR、重打光、放大、拆层，且与现有 `FalAdapter` 的 `https://fal.run/<model>` 协议不兼容，因此不能替代 fal 的 7 个非生图任务。

具体变更：

- 新增 `backend/.env.example`：列出真实测试所需的全部环境变量与占位符，不包含真实密钥；规划部分默认给出本机 Magpie 示例。
- 规划接本机 Magpie 代理：保持 `OPENAI_BASE_URL=http://127.0.0.1:3425/v1`，设置 `PLANNER_MODEL=antigravity/gemini-3.8-flash`（或 `opendesign/deepseek-v4.1-flash`）；不新增 Key、不新增费用。
- 待 fal 充值后，在 `CLOUD_PROVIDERS` 增加 fal 条目：`protocol: "fal"`、`base_url: "https://fal.run"`、声明 7 个非生图任务；密钥由操作者本地填写。
- 新增 `docs/real-provider-testing.md`：厂商注册入口、Key 格式、费用量级、`REAL_PROVIDER_SMOKE` / `REAL_PROVIDER_TASKS` / `LIVE_HEAVY` / `E2E` 运行矩阵、失败排查与结果记录。
- 新增 `just test-live-all`：按任务白名单运行全部 live 测试；保留现有 `test-live`。
- 记录一次真实测试结果（通过/跳过/失败原因）到 `docs/real-provider-testing.md`，不提交密钥。
- 非目标：不新增 provider 协议、不改路由与回退语义、不接入 fal 之外的非生图厂商、不把密钥写入仓库。

## Capabilities

### New Capabilities

无。本变更为纯配置、测试工具与文档，`.openspec.yaml` 已设置 `skip_specs: true`。

### Modified Capabilities

无。现有 `provider-registry` 与 `async-pipeline-and-provider` 的行为契约不变。

## Impact

- 新增：`backend/.env.example`、`docs/real-provider-testing.md`
- 修改：`Justfile`（新增 `test-live-all`）、本地 `backend/.env`（不提交）
- 不涉及：API schema、数据库迁移、前端产品代码、Provider 路由逻辑
