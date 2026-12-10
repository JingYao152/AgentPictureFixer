## Context

`CloudAPIProvider` 已按任务把请求路由到 `build_adapters()` 构建的适配器；`OpenAICompatibleAdapter`
集中承担鉴权、超时、重试、错误映射与响应解码，其 `_collect_refs()` 已能识别 `artifacts[].base64`。
`ProviderConfig` 目前没有线协议字段，`build_adapters()` 只会构造 OpenAI 兼容适配器。
NVIDIA 生图的路径、请求体、响应体与 OpenAI 图片接口三处都不同，无法靠 `task_endpoints` 覆盖解决
（body 里的 `model`/`n`/`size`/`response_format` 必须去掉）。动机见 `proposal.md`。

## Goals / Non-Goals

**Goals:**

- 在现有路由与降级链中接入 NVIDIA 托管 genai 生图，不改动 `CloudAPIProvider` 的调度逻辑。
- 配置层面用显式字段区分线协议，保持既有 provider 配置零改动。
- 用 mocked-HTTP 测试锁定 URL、请求体、`artifacts` 解码、多候选与错误降级。

**Non-Goals:**

- 不支持 NVIDIA genai 的图生图、编辑、inpaint、relight 等其他任务。
- 不修改 Magpie，也不从 Magpie 状态文件读取 key。
- 不引入 provider 模型目录或通用 payload 模板。
- 不做前端改动，不新增 API schema 或数据库迁移。

## Decisions

1. **继承 `OpenAICompatibleAdapter`，只覆盖 `generate()` 与 `_path_for()`。**
   复用 `_request()` 的凭据校验、超时、重试与 403/404/429 映射，以及 `_decode_images()` 的
   `artifacts[].base64` 解码；替代方案是独立适配器，但会重复约 100 行基础逻辑，没有收益。

2. **`_path_for()` 对非 `generate` 任务抛 `AdapterError(SERVICE_ERROR)`。**
   宁可路由层记录可读的失败原因，也不把 genai 生图请求错发给其他任务。这样即使配置误写了
   `tasks`，也不会产生语义错误的计费调用。

3. **`ProviderConfig.protocol` 使用 `Literal["openai", "nvidia-genai"]`，默认 `"openai"`。**
   默认值保证现有 `CLOUD_PROVIDERS` 与 legacy `openai_*` 配置行为不变；typo 会在配置解析时报错，
   而不是静默走错协议。替代方案是按 `base_url` 嗅探，隐式且易误判。

4. **`count > 1` 时循环请求，不使用 `n`。**
   NIM 托管 genai 的 working curl 不含 `n`；循环是最稳且可测试的行为。每张图使用独立随机 seed。

5. **步数按模型名中的 `schnell` 判定：4 步，其余 50 步。**
   仅覆盖已知的 flux 系列差异，不引入模型能力表；后续如需逐模型参数，再扩展配置。

6. **不新增错误码。**
   403/404/无可用图像统一落 `SERVICE_ERROR`，`hybrid` 模式沿用既有 mock 兜底并记录
   `fallback_reason`；`strict` 模式向调用方暴露该原因。

## Risks / Trade-offs

- [NVIDIA 账号未开启 Public API Endpoints，正确路径仍返回 403] → 实现后先用一次 live curl 验证；
  失败时向用户说明需要在 build.nvidia.com 开启权限，而不是继续改路径。
- [模型 ID 点/下划线不一致导致 404] → 以 catalog 的 `provider.api`（点号形式）为准，并在 live
  验证时确认 `flux.1-dev` 等实际可用的模型名。
- [免费层 40 RPM / credit 限制] → 429 已被映射为可重试错误，沿用现有重试与降级链。
- [`hybrid` 模式静默回落 Mock，前端看起来"成功但图不对"] → 测试断言 `fallback_reason`；
  排查时使用 `VISION_PROVIDER_STRICT=true`。
- [多候选串行请求增加延迟] → 与现有 `count` 语义一致，先保证正确性；如延迟不可接受再评估并发。

## Migration Plan

- 部署：无数据库或 API 迁移。用户在本地 `backend/.env` 的 `CLOUD_PROVIDERS` 中新增
  `protocol: "nvidia-genai"` 的 provider 条目即可启用（真实 key 不入库、不提交）。
- 回滚：删除该 provider 条目或改回 `openai`，路由自动回到原有 provider 链。

## Open Questions

无。
