## Why

当前图像生成只能打一个 OpenAI 兼容端点（`settings.openai_*`），上游限流（429）或无额度时整条链路直接掉到 mock，用户无法切换到其他可用服务，排障时也看不出是哪个上游出的问题。把端点升级为「可配置的多提供商 + 优先级回退」，让单一上游故障不再中断生成。

## What Changes

- 引入 `ImageGenAdapter` 协议：`generate(prompt, width, height, count) -> list[bytes]`，每个适配器通过构造函数显式接收 `base_url` / `api_key` / `model`，不再读取全局 `settings`。
- 首期只实现 `OpenAICompatibleAdapter`（`/images/generations` 形状），用不同配置实例化即可覆盖 SiliconFlow、火山方舟 Ark、智谱 BigModel、OpenAI。
- `config.py` 新增 `cloud_providers` 配置列表（`{name, kind, base_url, api_key, model, priority}`），并保留现有 `openai_*` 作为优先级最低的兼容项。
- `CloudAPIProvider` 退化为调度器：按 `priority` 依次尝试，全失败后落到 `mock_fallback`，并返回最终生效来源。
- **BREAKING**（仅内部契约）：生成来源从二值 `"cloud"` / `"mock"` 升级为 `"cloud:<provider>/<model>"`，前端判断由 `=== "cloud"` 改为前缀匹配，并展示来源名。
- 三条回退原因文案保持不变，且不得包含任何凭据。

**不在本期范围**：B 档异步轮询适配器（DashScope）、C 档 ComfyUI、按能力绑定不同提供商。这些留待后续 change。

## Capabilities

### New Capabilities

- `provider-registry`: 配置驱动的生图适配器注册表与优先级回退语义，含来源标识格式。

### Modified Capabilities

- `cloud-models-sam-and-export`: 「Generation provenance is visible」要求中的来源标识从二值升级为 `cloud:<provider>/<model>`，并要求编辑器展示具体上游。

## Impact

- `backend/app/core/config.py`：新增 `cloud_providers` 配置结构。
- `backend/app/providers/`：新增适配器模块；`cloud_provider.py` 改写为调度器。
- `backend/app/worker/worker.py`：来源字符串透传（签名不变）。
- `backend/tests/test_cloud_provider.py`：补充优先级降级、凭据泄漏、来源格式测试。
- `frontend/src/features/studio/StudioEditorPage.tsx`：来源渲染改为前缀匹配并显示来源名。
- 不涉及数据库迁移，不改 `BaseVisionProvider` 方法签名。
