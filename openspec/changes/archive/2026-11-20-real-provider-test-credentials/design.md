## Context

See `proposal.md` — Why. 当前装配方式：

- `backend/app/core/config.py` 的 `Settings.image_providers()` 读取 `CLOUD_PROVIDERS`（JSON 数组），再追加 legacy `openai_*` 条目（`name="magpie"`，仅 `generate`）。
- `backend/app/providers/adapters.py` 的 `build_adapters()` 按 `protocol` 选择适配器：`openai`、`nvidia-genai`、`fal`。没有凭据且非 loopback 的 provider 会被跳过。
- `DEFAULT_FAL_TASK_MODELS` 已给出非生图任务的默认模型；`FalAdapter` 用 `Authorization: Key <api_key>` 鉴权，URL 为 `https://fal.run/<model>`。
- 测试门禁：`REAL_PROVIDER_SMOKE=1` 才跑 `tests/test_real_provider_smoke.py`；`REAL_PROVIDER_TASKS` 可按任务白名单收窄；`E2E=1` 才跑 `tests/e2e/`；`LIVE_HEAVY=1` 才跑重负载生成用例。

## Goals / Non-Goals

**Goals:**

- 给操作者一份可直接照做的 Key 注册清单，以及每把 Key 对应的环境变量、协议、任务与验证命令。
- 让 fal 的 7 个非生图任务在本地 `.env` 中一次性装配完成，`hybrid` 模式不再静默回退 Mock。
- 用 `just test-live-all` 一条命令按任务白名单跑真实视觉链路，并把结果记录成可复查的证据。
- 仓库内只提交占位符，不提交任何真实密钥。

**Non-Goals:**

- 不新增 provider 协议或适配器；不接入 fal 之外的第三方非生图厂商。
- 不改变 `CloudAPIProvider` 的路由、重试、回退与 `source`/`fallback_reason` 语义。
- 不把真实测试纳入默认 `just verify`（默认测试仍离线、零费用）。
- 不处理 GPU 本地部署、模型自托管或账单对账。

## Decisions

### 1. 非生图任务统一走 fal.ai，而不是新增协议

`FalAdapter` 已覆盖 `remove_background`、`segment`、`decompose_layers`、`ocr`、`inpaint`、`relight`、`upscale`，且 `DEFAULT_FAL_TASK_MODELS` 已给出默认模型。新增厂商需要新适配器与新测试，收益低于直接用现成路径。

备选：Replicate / Stability / 自建 OpenAI 兼容网关——都需要新协议或新模型适配，当前不做。

### 2. Key 放在 `CLOUD_PROVIDERS` 的内联 `api_key`，不新增环境变量插值

`ProviderConfig.api_key` 是现有契约；`Settings` 从 `.env` 读取 JSON 后直接构造。新增 `${FAL_KEY}` 插值属于代码改动，且会引入“变量未展开时把字面量当密钥”的新失败模式。本变更保持内联，`.env.example` 用 `<YOUR_FAL_KEY>` 占位。

备选：新增 `FAL_API_KEY` 等独立变量并在 `image_providers()` 里注入——更符合 12-factor，但需要改配置代码与测试，留到部署阶段再做。

### 3. 规划用本机 Magpie 代理的 `antigravity/gemini-3.8-flash`

`planner.py` 用 `ChatOpenAI(model=PLANNER_MODEL, base_url=OPENAI_BASE_URL, api_key=OPENAI_API_KEY)`。本机 Magpie 代理（`http://127.0.0.1:3425/v1`）已暴露以下模型：

- `antigravity/gemini-3.8-flash`
- `opendesign/deepseek-v4.1-flash`
- `nvidia/minimaxai/minimax-m3.1-flash`
- `openrouter/qwen/qwen3.5-9b`

当前选择：保持 `OPENAI_BASE_URL=http://127.0.0.1:3425/v1`，只改 `PLANNER_MODEL=antigravity/gemini-3.8-flash`（或 `opendesign/deepseek-v4.1-flash`）。不新增 Key、不新增费用；legacy `magpie` 生图兜底与规划共用同一个 base URL，不存在 404 耦合。

```bash
OPENAI_BASE_URL=http://127.0.0.1:3425/v1
OPENAI_API_KEY=local
PLANNER_MODEL=antigravity/gemini-3.8-flash
```

备选：NVIDIA NIM（`https://integrate.api.nvidia.com/v1` + `minimaxai/minimax-m3.1-flash`）、OpenRouter（`https://openrouter.ai/api/v1` + `google/gemini-3.1-flash-lite`）。只有 Magpie 不可用时才切换；切换时注意 `OPENAI_BASE_URL` 同时被 legacy `magpie` 生图 provider 使用，目标端点没有 `/images/generations` 时该兜底会 404。

### 3.1 OpenRouter 不能替代 fal 的 7 个非生图任务

OpenRouter 的 Image API 是 `POST /api/v1/images`，支持文生图、图生图、`markup`（透明 PNG 覆盖层）和 `background: transparent`；不支持分割、OCR、重打光、放大、拆层。现有 `FalAdapter` 走 `https://fal.run/<model>`，`OpenAICompatibleAdapter` 走 `/images/generations`，都与 `/api/v1/images` 的请求/响应形状不兼容。要用 OpenRouter 覆盖其中一部分，需要新写适配器，且仍缺 4 个任务，测试价值低于直接等 fal 充值。

### 3.2 非生图 provider 备选

| 方案 | 覆盖任务 | 现有适配器可直接用？ | 成本/门槛 |
| --- | --- | --- | --- |
| fal.ai | 全部 7 个 | 是（`FalAdapter`） | 最低充值 $10，按调用扣 |
| NVIDIA NIM | OCR（`nemotron-ocr-v2` / `nemoretriever-ocr` / `nemotron-parse`）；指令式编辑有 `qwen-image-edit` | 否（`NvidiaGenAIAdapter` 只实现 `generate`） | 现有 Key 的免费额度；无 mask 级抠图/分割/重绘/放大/重打光 NIM |
| Replicate | 全部 7 个 | 否（predictions + 轮询，需新适配器） | 新账号预充值，按量计费 |
| Hugging Face Inference Providers | 多数（BiRefNet、SAM 等） | 否（API 形状因任务而异） | 免费 $0.10/月，PRO $2/月，之后按量 |
| Stability / Clipdrop / Bria / Photoroom | 背景移除、重绘、放大、重打光的子集 | 否（各自 REST API） | 各家定价 |
| OpenRouter | 生成、图生图、`markup` 局部编辑、透明背景 | 否（`/api/v1/images` 与现有协议不兼容） | 已有 $16 余额 |

结论：fal 是唯一“一把 Key + 现有适配器 + 覆盖全部 7 个任务”的路径；其他方案都要写新适配器且覆盖不全。若只是为了真实测试，$10 余额比新增 2–3 个适配器更省。

### 3.3 参考：编程导航原项目的配置

原项目（`yuyuanweb/ai-picture-editor`）采用“单付费厂商 + 本地 CV”方案，只需 `DASHSCOPE_API_KEY`：

- 生图/编辑/规划：阿里云百炼 DashScope（`qwen-image-3.0-pro`、`qwen-image-edit-max`、`qwen-plus`）。
- 抠图/分割/OCR：本地 rembg（u2net）、rembg SAM ONNX、RapidOCR，模型下载后零调用费。
- 重打光：无 AI 重打光，只有 PIL 调色。
- 放大：`qwen-image-edit-max` 提示词放大，最大边 2048，不是真超分。
- 重绘：整图 edit + 客户端遮罩合成，不是专用 inpaint。
- 拆层：rembg + `cv2.inpaint` + edit 重建，不是单一模型。

与本项目计划的差异：原项目更简单、更便宜，但能力覆盖弱；本项目用 NVIDIA 生图 + fal 专用非生图模型 + 本机 Magpie 规划，能力和质量更强，代价是多 provider 配置和 fal 的 $10 最低充值。结论：不为省 $10 重写架构；若未来要降本，可另开变更引入 DashScope/本地 CV 适配器。

### 4. 测试入口分三层，费用与依赖递增

| 命令 | 环境变量 | 依赖 | 用途 |
| --- | --- | --- | --- |
| `just test-live` | `REAL_PROVIDER_SMOKE=1` | 仅出网 | 逐任务真实 smoke；未配置的 provider 自动 skip |
| `just test-live-all` | `REAL_PROVIDER_SMOKE=1` + 全任务白名单 | 仅出网 | 一次跑完 8 个任务的真实 smoke |
| `just test-e2e` | `E2E=1` | API、worker、Postgres、Redis | 真实 provider 的全链路（含 SSE、Revision、导出） |

`just test-live-all` 定义为：

```bash
cd backend && REAL_PROVIDER_SMOKE=1 \
  REAL_PROVIDER_TASKS=generate,remove_background,segment,decompose_layers,ocr,inpaint,relight,upscale \
  uv run pytest -m live -q
```

`REAL_PROVIDER_TASKS` 仍可单独覆盖，便于先只验证一把 Key。

### 5. 结果记录只写“通过/跳过/失败原因”，不写密钥与完整响应

`docs/real-provider-testing.md` 记录：日期、命令、每个任务的 `result.source`、耗时、失败原因（`AdapterError.reason` 的安全文案）、估算费用。密钥只出现在本地 `.env`。

## Key 矩阵（操作者照此注册）

| 厂商 | 注册入口 | Key 形态 | 环境变量/字段 | 覆盖任务 |
| --- | --- | --- | --- | --- |
| NVIDIA | `https://build.nvidia.com` | `nvapi-...` | `CLOUD_PROVIDERS[].api_key`（`protocol: "nvidia-genai"`） | `generate` |
| fal.ai（暂缓） | `https://fal.ai/dashboard/keys` | `<key_id>:<key_secret>` | `CLOUD_PROVIDERS[].api_key`（`protocol: "fal"`） | 7 个非生图任务 |
| Magpie 本机代理（当前选择） | `http://127.0.0.1:3425/v1` | 无需新 Key（`OPENAI_API_KEY=local`） | `OPENAI_BASE_URL`、`PLANNER_MODEL` | `planner` |
| NVIDIA NIM（备选） | `https://build.nvidia.com/minimaxai/minimax-m3.1-flash` | `nvapi-...` | `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`PLANNER_MODEL` | `planner` |
| OpenRouter（备选） | `https://openrouter.ai/keys` | `sk-or-v1-<your-key>` | `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`PLANNER_MODEL` | `planner` |
| Cloudflare R2 / AWS S3（可选） | 各厂商控制台 | Access Key + Secret | `STORAGE_ACCESS_KEY`、`STORAGE_SECRET_KEY`、`STORAGE_ENDPOINT_URL` | 存储 |
| Resend（可选） | `https://resend.com` | `re_...` | `RESEND_API_KEY` | 验证邮件 |
| Google / GitHub OAuth（可选） | 各厂商开发者控制台 | Client ID + Secret | `GOOGLE_*` / `GITHUB_*` | 第三方登录 |

Magpie / NVIDIA NIM / OpenRouter 都只用于规划；不要把它们当作 fal 的替代。fal 充值前，7 个非生图任务继续走 Mock，live 测试会以 `No real ... provider is configured` 明确 skip。

fal 的 `CLOUD_PROVIDERS` 条目（密钥本地填写）：

```json
{
  "name": "fal",
  "base_url": "https://fal.run",
  "model": "fal-ai/birefnet",
  "api_key": "<YOUR_FAL_KEY>",
  "priority": 20,
  "protocol": "fal",
  "tasks": [
    "remove_background", "segment", "decompose_layers",
    "ocr", "inpaint", "relight", "upscale"
  ],
  "timeout_seconds": 120,
  "max_retries": 1
}
```

任务与默认模型：

| 任务 | 默认模型 | 备注 |
| --- | --- | --- |
| `remove_background` | `fal-ai/birefnet` | 输出 RGBA；v1 页面标价 $0/compute second |
| `segment` | `fal-ai/sam-3/image` | 支持点选与文本提示；$0.005/request |
| `decompose_layers` | 组合：BiRefNet + FLUX Fill | 两次上游调用，费用与耗时翻倍 |
| `ocr` | `fal-ai/paddleocr-vl`（当前 404）→ `fal-ai/florence-2-large/ocr-with-region` | 后者返回 `results.quad_boxes`，需补解析 |
| `inpaint` | `fal-ai/flux-pro/v1/fill` | 输入原图 + 白底黑字 mask；$0.05/MP，向上取整 |
| `relight` | `fal-ai/iclight-v2` | 文本描述光照；$0.1/MP |
| `upscale` | `fal-ai/esrgan` | 按 `scale` 输出；$0.00111/compute second |

### 参考价格（2026-11，fal.ai）

| 任务 | 计费单位 | 参考价 | 1MP 单次估算 |
| --- | --- | --- | --- |
| `remove_background` | compute second | $0（BiRefNet v2 约 $0.0008/s） | < $0.005 |
| `segment` | request | $0.005/次 | $0.005 |
| `decompose_layers` | 组合 | 见抠图 + 重绘 | ~$0.05–0.10 |
| `ocr` | compute second | $0（Florence-2） | ~$0 |
| `inpaint` | megapixel（向上取整） | $0.05/MP | $0.05–0.10 |
| `relight` | megapixel | $0.1/MP | $0.10–0.20 |
| `upscale` | compute second | $0.00111/s | ~$0.001–0.01 |

一次 7 任务全量 smoke（1MP 输入）约 $0.3–0.4；$10 余额可跑 25–30 轮。256×256 的 smoke 更便宜（FLUX Fill 最低 $0.05/次）。价格以 `https://fal.ai/models/<endpoint-id>/llms.txt` 为准。

若 fal 已下线某个模型，在 `CLOUD_PROVIDERS[].task_models` 里覆盖，不改代码；OCR 的 `quad_boxes` 解析属于代码改动，单独在 tasks 2.5 处理。

## Risks / Trade-offs

- **fal 需要绑定支付方式，部分区域受限** → 先用最小额度；用 `REAL_PROVIDER_TASKS` 单任务验证，确认可用后再跑全量。
- **`decompose_layers` 是两次 fal 调用** → 费用与耗时约为单任务的 2 倍；`TOOL_DEADLINE_SECONDS` 已给到 900s，测试时优先单任务跑通再跑拆层。
- **fal 模型名可能随目录调整** → live 测试会以 `AdapterError` 暴露；用 `task_models` 覆盖，不新增代码。
- **fal OCR 默认模型 404** → `fal-ai/paddleocr-vl` 当前不可用；改用 `fal-ai/florence-2-large/ocr-with-region`（$0/compute second），并补 `results.quad_boxes` 解析；验证 `REAL_PROVIDER_TASKS=ocr just test-live`。
- **NVIDIA 免费额度/限流** → `max_retries=1` 与指数退避已生效；`count` 保持 1，避免一次 smoke 消耗多张额度。
- **`OPENAI_BASE_URL` 与 legacy `magpie` 生图 provider 耦合** → 见 Decisions 3；只影响 NVIDIA 失败后的最后兜底，不改变主路径。
- **Magpie 代理不可用或模型工具调用不稳定** → `plan_with_llm` 失败时返回 `None`，Agent 会走规则回退；先试 `antigravity/gemini-3.8-flash`，再试 `opendesign/deepseek-v4.1-flash`，都不可用时切 NVIDIA NIM / OpenRouter。
- **密钥泄漏** → `.env` 已被 `.gitignore` 忽略；`.env.example` 只放占位符；不要把 `CLOUD_PROVIDERS` 原样打印到日志或提交到 issue。

## Migration Plan

1. 确认现有 NVIDIA Key 可用（生图）；确认本机 Magpie 代理在 `http://127.0.0.1:3425/v1` 运行并暴露 `antigravity/gemini-3.8-flash`；fal 待充值后再做。
2. 复制 `backend/.env.example` 为 `backend/.env`（或直接在现有 `.env` 上补字段），填入 NVIDIA Key；保持 `OPENAI_BASE_URL=http://127.0.0.1:3425/v1`，设置 `PLANNER_MODEL=antigravity/gemini-3.8-flash`。
3. 重启 API 与 worker（`just dev-backend` 与 worker 进程），访问 `GET /api/providers/capabilities` 确认 `generate` 解析到 `nvidia`；规划用一次真实指令验证。
4. 先跑 `REAL_PROVIDER_TASKS=generate` 的 `just test-live`；fal 充值后补 fal 条目，再跑 `just test-live-all` 与 `just test-e2e`，记录结果。
5. 回滚：删除 fal 条目或设 `VISION_PROVIDER_MODE=mock`，重启即可；无数据库迁移。

## Open Questions

- 是否需要把 `PLANNER_*` 从 `OPENAI_*` 拆成独立配置——当前不拆，等规划厂商与生图厂商不是同一家时再评估。
- fal 充值时间——不影响配置结构；充值前 7 个非生图任务继续用 Mock，live 测试明确 skip。

## 执行结果（2026-11-20）

实际落地路径与本文最初的 fal 方案不同：

- 生成与编辑：阿里云百炼 Token Plan Essential（北京端点、`sk-sp-` Key、`qwen-image-3.0-pro`），复用现有 `DashScopeAdapter`，无代码改动。
- 其余 6 个任务：本地 CV（rembg u2net/SAM、RapidOCR、Pillow 调色、pyvips 放大）。
- fal 未充值；其 7 任务覆盖保留为 performance 档的后续选项，相关任务按“未执行”记录，未伪装为完成。
- NVIDIA 保留在 `CLOUD_PROVIDERS` 作为生成兜底。
- 8 任务 smoke 与全量 e2e 均通过；命令矩阵与结果记录见 `docs/real-provider-testing.md`。
- 期间修复了 5 个依赖开发机 `.env` 的测试隔离问题：profile 与模型名被本地真实配置污染，改为显式构造或 `_env_file=None`。
