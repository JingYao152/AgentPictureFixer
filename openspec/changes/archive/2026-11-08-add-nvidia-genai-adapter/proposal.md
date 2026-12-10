## Why

NVIDIA NIM 的托管生图 API 不在 OpenAI 兼容的 `integrate.api.nvidia.com/v1/images/generations`，而在
`ai.api.nvidia.com/v1/genai/{publisher}/{model}`，请求体与响应体也完全不同。当前 `CloudAPIProvider`
只能连接 OpenAI 兼容端点，经 Magpie 调用 NVIDIA 生图会稳定返回 404（Magpie issue #5272 仍未修复）。
项目侧直连 NVIDIA 可以绕过这个故障点，让已有 NIM key 真正可用于文生图。

## What Changes

- 新增 `NvidiaGenAIAdapter`，只覆盖 `generate`：复用现有 `_request()`（鉴权、超时、重试、错误映射）
  与 `_decode_images()`（`artifacts[].base64`），仅重写请求体与路径。
- 请求发往 `{base_url}/genai/{model}`，body 仅含 `prompt`、`width`、`height`、`seed`、`steps`；
  `flux.1-schnell` 使用 `steps=4`，其余默认 50。
- `count > 1` 时循环请求（NIM 托管生图不支持一次返回多张）。
- `ProviderConfig` 新增 `protocol` 字段，默认 `openai`；`build_adapters()` 按 `protocol` 选择适配器类。
- 新增 mocked-HTTP 单元测试，覆盖 URL、请求体、`artifacts` 解码、多次请求与 403 降级。
- 本地 `backend/.env` 增加 NVIDIA provider 配置示例（真实 key 不入库、不提交）。

## Capabilities

### New Capabilities

无新增能力；本次变更为现有 provider 注册表增加一种非 OpenAI 线协议。

### Modified Capabilities

- `provider-registry`: provider 配置新增显式 `protocol`，并新增 NVIDIA genai 线协议的路由、
  请求/响应契约与错误降级要求。

## Impact

- `backend/app/core/config.py`：`ProviderConfig.protocol`。
- `backend/app/providers/adapters.py`：`NvidiaGenAIAdapter` 与 `build_adapters()` 选择逻辑。
- `backend/tests/test_cloud_provider.py`：适配器契约测试与降级测试。
- `backend/.env`：本地配置 NVIDIA provider（仅本地，不提交）。
- 不涉及 API schema、数据库迁移或前端改动；`hybrid` 模式下 403/404 仍按既有规则回落到 Mock
  并记录 `fallback_reason`。
