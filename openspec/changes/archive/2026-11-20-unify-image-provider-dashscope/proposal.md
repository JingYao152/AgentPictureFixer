## Why

budget 档目前把图像工作拆给三方：生图依赖 NVIDIA 或本机 Magpie 代理，编辑走 DashScope，放大则是把付费的图像编辑模型当成 prompt 驱动的缩放器。把生图与编辑统一到同一个 DashScope 凭证上，可以去掉一个外部依赖和一层配置；而放大本质是确定性重采样，不需要生成模型。

## What Changes

- DashScope 适配器新增文生图：复用编辑所用的同一个 `multimodal-generation` 端点，消息只含文本、不含图片；新增 `DASHSCOPE_GENERATE_MODEL`（默认 `qwen-image-2.0`）。
- budget 档调整任务分配：DashScope 声明 `generate` 与 `inpaint`；生图先走 DashScope，失败时仍由现有路由按 priority 回退到 Magpie/OpenAI 兼容条目。
- `upscale` 从 DashScope 移到本地 CV provider，使用 Pillow/pyvips 的确定性重采样实现；删除基于 prompt 的 DashScope 放大路径与 `_UPSCALE_PROMPT`。
- 同步更新 provider profile 测试、`.env.example` 与 `docs/provider-profiles.md` 的任务矩阵。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `provider-registry`: DashScope 协议新增文生图行为；budget 预设的逐任务 provider 分配变化（`generate` 移到 DashScope，`upscale` 移到本地 CV）。
- `async-pipeline-and-provider`: `upscale` 由确定性本地重采样提供，不再调用生成式图像编辑模型。

## Impact

- `backend/app/providers/dashscope_adapter.py`：新增 `generate`，与 `_edit` 共享请求/解析逻辑，移除 prompt 式 `upscale`。
- `backend/app/providers/local_cv_adapter.py`：实现本地 `upscale`。
- `backend/app/core/config.py`：新增 `dashscope_generate_model`；调整 budget profile 的任务集与逐任务模型。
- `backend/tests/test_dashscope_adapter.py`、`test_provider_profiles.py`、`test_provider_capabilities.py`：更新断言并补生图覆盖。
- `backend/.env.example`、`docs/provider-profiles.md`：更新统一后的 budget 矩阵。
- 不改 API schema、前端与数据库；能力报告会自动反映新的任务分配。
