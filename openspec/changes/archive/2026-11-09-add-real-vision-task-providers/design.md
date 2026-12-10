## Context

provider 抽象、任务路由、能力查询与 `nvidia-genai` 生图已经落地（动机见 `proposal.md`）。`OpenAICompatibleAdapter` 把每个任务映射到固定的 OpenAI 风格路径（`/images/remove-background` 等），只适合实现了这些自定义路径的网关；`ProviderConfig` 已有 `tasks`、`task_models`、`task_timeouts`、`task_endpoints`、`priority` 等字段，但没有任何真实非生图模型接入。Phase A 报告确认：除 `generate` 外六个任务全部由 Mock 兜底。

本设计选择 fal.ai 作为第一个真实非生图后端：它用同步 HTTP 统一暴露 BiRefNet、SAM-2、LaMa、FLUX Fill、IC-Light 与超分模型，响应形状稳定，不需要像 Replicate 那样先创建 prediction 再轮询。`generate` 继续由现有 NVIDIA `nvidia-genai` provider 提供，不进入本次 fal 范围。Replicate / 自托管网关仍可在 `VisionAdapter` 协议下作为后续协议加入。

## Goals / Non-Goals

**Goals:**

- 六个非生图任务在配置了凭据时由真实上游执行，能力查询与 provenance 能区分真实与 mock。
- 模型 ID 全部可配置且默认值有文档；替换模型不需要改代码。
- 掩码 / 抠图输出尺寸与格式稳定，worker 不需要为每个 provider 做特判。
- 离线测试默认零外网、零成本；live smoke 显式开启并限制调用次数。

**Non-Goals:**

- 不接入 Replicate / 自托管网关（保留协议扩展点）。
- 不改 worker 工具分支（另见 `complete-async-tool-execution`）。
- 不做成本记账落库、配额、计费。
- 不实现 OCR 文字层或前端 provider 选择 UI。

## Decisions

1. **新增 `fal` 协议而不是复用 `openai` 协议。**
   - fal 的同步接口是 `POST {base_url}/{model}`，body 由模型 schema 决定，结果通常是 `images[].url`；OpenAI 兼容适配器按任务固定路径且 body 形状是自定义网关约定，无法表达 fal 的模型路径。
   - 替代方案 Replicate：需要 prediction 生命周期与轮询，首个后端成本更高；替代方案自托管网关：需要用户自己部署 ComfyUI / 推理服务，不适合作为默认路径。
   - `build_adapters` 按 `ProviderConfig.protocol` 分派；省略协议时保持现有“按 OpenAI 兼容处理”的行为。

2. **默认模型目录放在代码常量里，`task_models` 覆盖。**
   - 默认值：`remove_background=fal-ai/birefnet`、`segment=fal-ai/sam-3/image`（同时接受 prompt 与 points）、`inpaint=fal-ai/flux-pro/v1/fill`（可覆盖为 LaMa）、`relight=fal-ai/iclight-v2`、`upscale=fal-ai/esrgan`。`generate` 不在 fal 默认目录内。
   - 这些 ID 会随平台演进，所以代码只提供默认值，配置可逐任务覆盖；文档记录默认值并在 live smoke 中验证。
   - 不新增 `task_models` 之外的配置字段。

3. **`decompose_layers` 在适配器内组合。**
   - 先用 `remove_background` 得到 RGBA 主体，再把主体 alpha 作为 mask 调用 `inpaint` 修复背景，返回 `{subject, background}`。
   - 替代方案：worker 分两次任务调用再组合。否决原因：provider 契约要求一次任务返回两份输出，路由与 provenance 会变得含混；适配器内组合可以复用同一 provider 的凭据、超时与重试。
   - 组合失败直接抛错，不返回半成品。

4. **`segment` 增加可选 `prompt`，保持点选兼容。**
   - `BaseVisionProvider.segment(image_data, points, prompt=None)`；`CloudAPIProvider` 透传；`MockVisionProvider` 接受但忽略 prompt。
   - 不支持 prompt 的适配器在 `prompt` 非空且 `points` 为空时抛 `AdapterError`，路由继续下一个 provider；这使 `select_region_by_prompt` 在没有 grounded 模型时显式失败而不是拿椭圆占位。
   - 替代方案新增 `VisionTask.GROUNDED_SEGMENT`：需要改任务枚举、所有适配器与配置；否决。

5. **归一化在适配器出口完成。**
   - 去背景结果统一为源分辨率 RGBA PNG；分割 mask 用现有 `normalize_mask_bytes` 转 8-bit alpha PNG 并缩放到源尺寸；`decompose` 两份输出同尺寸。
   - 复用 `image_svc`，不新增图像工具库。

6. **测试分两层。**
   - mocked-HTTP：用 `httpx.MockTransport` 断言 URL、鉴权头、body 与解码；默认 `pytest` 全部离线。
   - live：`REAL_PROVIDER_SMOKE=1` + `REAL_PROVIDER_TASKS` 任务白名单；每任务 1 次调用、小图（≤ 768），并在报告记录延迟与结果。

7. **配置示例不写入仓库 `.env`。**
   - 文档给出 `CLOUD_PROVIDERS` JSON 示例与 `task_models` 覆盖方式；凭据只放本地环境。

## Risks / Trade-offs

- [平台模型 ID 或 schema 漂移] → 模型 ID 可配置；mocked 契约测试 + live smoke 在升级时暴露；默认值集中在常量便于一处更新。
- [上游延迟超过 60s] → `task_timeouts` 按任务设置（重活 120s），复用现有 timeout 映射与 `ProviderTimeoutError`。
- [429 / 免费额度] → 现有 `max_retries` 与可重试错误映射；live 测试限制调用次数。
- [输入图过大被上游拒绝] → 适配器上传前按任务上限缩放，mask 归一化回源分辨率；具体上限在任务中验证。
- [真实模式无凭据导致产品不可用] → 默认 `hybrid` 保留 mock 兜底并披露 fallback reason；`real` 模式明确失败。
- [字体 / 尺寸 / 透明通道差异] → 去背景强制 RGBA PNG；分割强制 alpha mask；测试断言尺寸与通道数。

## Migration Plan

1. 部署代码，`CLOUD_PROVIDERS` 追加一个 `protocol: "fal"` 的 provider，先只声明 `remove_background`。
2. 验证 live smoke 与能力查询后，逐任务把 `tasks` 扩展到 `segment`、`inpaint`、`relight`、`upscale`、`decompose_layers`；`generate` 始终保留在 NVIDIA provider 上。
3. 回滚：从 `tasks` 移除任务即可回到 mock 兜底；代码保留不影响现有 NVIDIA provider。

## Open Questions

- 已按 2026-11-09 的 fal 模型页核实默认 ID（BiRefNet、SAM 3、FLUX Fill pro、IC-Light v2、ESRGAN）；平台目录演进时用 `task_models` 覆盖，不影响 specs 与任务拆分。
