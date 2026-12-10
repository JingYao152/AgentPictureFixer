## Context

见 `proposal.md` — Why。当前约束：

- `DashScopeAdapter._edit()` 已走同步接口 `POST /api/v1/services/aigc/multimodal-generation/generation`，请求体为 `input.messages[0].content = [{image: dataURI}, {text: prompt}]`，从 `output.choices[].message.content[].image` 取临时 URL 并立即下载。
- 阿里云 qwen-image 文生图使用同一端点与同一响应结构，只是 `content` 仅含一个 `{text}` part。尺寸用 `{w}*{h}`，候选数用 `n`。
- `CloudAPIProvider.run_task()` 按 priority 依次尝试声明了该任务的 adapter；budget 档 DashScope priority 5（低于常见的显式 provider 10，保证生图优先阿里云），Magpie 兜底条目 priority 1000，回退无需新代码。
- `ProviderConfig.task_models` 已支持逐任务模型覆盖；`build_adapters()` 对 `dashscope` 协议直接构造 `DashScopeAdapter`。
- 本地 CV 依赖通过可选 `cv` extra 安装；`pyvips` 是核心依赖，已被 `adapters.py` 用于 mask 处理。本地 `upscale` 必须保留源图位深（项目支持 16-bit 导出）。

## Goals / Non-Goals

**Goals:**

- budget 档下 `generate` 与 `inpaint` 都由 DashScope 提供，只需一个 `DASHSCOPE_API_KEY`。
- 生图请求复用现有编辑适配器的鉴权、错误分类、结果下载逻辑，不引入第二套 HTTP 客户端。
- `upscale` 不调用任何生成式模型，不产生上游费用；输出尺寸严格等于源尺寸 × scale。
- 自定义 `CLOUD_PROVIDERS` 的既有行为与路由优先级不变。

**Non-Goals:**

- 不改 performance 档（fal 仍提供全部非生图任务）。
- 不改 custom 档默认值；不把 NVIDIA 从 `CLOUD_PROVIDERS` 中移除。
- 不接入万相 `wan*` 的异步任务接口（提交 + 轮询）。
- 不做真正的超分细节恢复（Real-ESRGAN/waifu2x 等模型）。
- 不改前端、API schema、数据库。

## Decisions

### 1. 生图复用原生 multimodal-generation 端点

`generate` 与 `_edit` 共用一个内部请求方法：接收 `content` parts、模型、尺寸、`n`，完成 POST、状态码映射、`output.choices` 解析与结果下载。

- 理由：同一端点、同一响应结构、同一鉴权，代码增量最小；官方 qwen-image 文生图文档确认 `content` 只含一个 `text` part。
- 替代方案：OpenAI 兼容的 `/compatible-mode/v1/images/generations`（`data[].b64_json`）。需要第二套 base path 与响应解析，且与现有编辑路径分裂，放弃。
- 生成时 `content = [{"text": prompt}]`，`parameters = {size, n, watermark: False}`；编辑保持 `content = [{image}, {text}]`，取第一张结果。

### 2. 生成模型默认 `qwen-image-2.0`，可逐任务覆盖

新增 `Settings.dashscope_generate_model`，budget 预设在 `ProviderConfig.task_models` 中写入 `{GENERATE: dashscope_generate_model, INPAINT: dashscope_edit_model}`。

- 理由：官方 qwen-image 文生图文档推荐 `qwen-image-2.0` / `qwen-image-2.0-pro`，支持 512–2048 与文本渲染；模型随账号开通情况可能不同，环境变量可覆盖。
- 替代方案：把生成模型放进 `CLOUD_PROVIDERS` JSON 覆盖 —— 对只想设一个 key 的 budget 用户太重。

### 3. 候选数用单请求 `n=count`

一次请求返回全部候选，解析每个 choice 的图片 URL。

- 理由：DashScope 按张计费，单请求省往返；qwen-image 2.0 支持 `n`。
- 替代方案：逐张请求（NVIDIA 适配器风格）—— 4 张候选串行 4 次，放大超时风险。若某模型限制 `n=1`，上游返回稳定错误并由路由重试/回退，不做静默拆单。

### 4. 本地 upscale 用 pyvips 重采样

`LocalCVAdapter.upscale()` 在线程池中执行：`pyvips.Image.new_from_buffer(data, "")` → 按精确目标尺寸 `resize(scale_x, vscale=scale_y)` → `pngsave_buffer()`。

- 理由：pyvips 保留位深、alpha 与色彩配置；Pillow 对 `I;16` 与调色板模式的 `resize` 行为不稳，会损害项目已支持的 16-bit 导出。`pyvips` 已是核心依赖，CPU 路径无模型下载。
- 替代方案 A：Pillow `Image.Resampling.LANCZOS` —— 代码更短，但 16-bit/调色板路径有真实缺口。
- 替代方案 B：本地超分模型 —— 需要模型权重与额外依赖，超出本次范围，列为后续可选增强。
- `_fit_size()` 等编辑专用逻辑不参与 upscale；输出尺寸由 worker 传入的 scale 决定。

### 5. DashScope 不再声明 `upscale`，但保留拒绝占位

budget 预设把 `UPSCALE` 从 DashScope 任务集移除并加入 local-cv；`DashScopeAdapter.upscale()` 改为抛出安全的 `AdapterError`（与 local-cv 原先的拒绝风格一致），而不是删除方法。

- 理由：`CloudAPIProvider` 通过 `getattr(adapter, ADAPTER_METHODS[task])` 取方法；自定义配置若仍声明 DashScope `upscale`，删除方法会抛 `AttributeError` 而不是可路由的失败。保留拒绝让路由继续到下一个 provider。
- 替代方案：直接删除 —— 对旧自定义配置是硬崩溃。

### 6. 保留 Magpie 作为生图兜底

`image_providers()` 末尾仍追加 `openai_*` 条目；DashScope priority 20 先试，失败后回退。严格模式或去掉 `OPENAI_BASE_URL` 即可让失败直接暴露。

## Risks / Trade-offs

- [qwen-image 模型在账号中未开通] → 上游返回凭证/模型错误，router 回退 Magpie；`DASHSCOPE_GENERATE_MODEL` 可切到已开通模型。
- [单请求 `n=count` 被某模型拒绝] → 路由记录失败并回退；不回退到逐张请求，避免掩盖配置问题。
- [本地 CV 依赖未安装，budget 档无 upscale 真实 provider] → 与 remove_background 等任务一致：能力报告显示 mock 解析，strict 模式直接失败；文档说明需 `uv sync --extra cv`。
- [本地重采样不恢复细节，高倍放大偏软] → 在文档中说明其为插值放大；需要细节增强时再引入本地超分模型或 fal ESRGAN。
- [未归档的 `add-provider-profiles` 变更也修改 budget 矩阵] → 本次 delta 以当前主 spec 为基准；归档顺序若冲突，以本变更的任务矩阵为准并同步主 spec。
- [16-bit 输入经 pyvips 输出仍为 16-bit，文件较大] → 符合项目无损导出的预期；不做隐式降位。

## Migration Plan

1. 部署后重启 API 与 worker（`PROVIDER_PROFILE` 在进程启动时读取）。
2. 已有部署只需保留 `DASHSCOPE_API_KEY`；可选设置 `DASHSCOPE_GENERATE_MODEL`。
3. 回滚：切回 `PROVIDER_PROFILE=custom` 恢复原 `CLOUD_PROVIDERS` 路由，或恢复上一版本镜像；无数据库迁移。
