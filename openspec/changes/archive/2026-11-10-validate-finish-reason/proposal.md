## Why

NVIDIA `nvidia-genai` 上游可能返回带 base64 图片但 `finishReason` 不是 `SUCCESS` 的 artifact（例如内容过滤）。当前适配器只解码图片，不检查 `finishReason`，会把不安全或不完整的结果当作成功图片返回，违反现有 provider 契约中"没有可用图片时返回安全错误"的要求。

## What Changes

- 在 `NvidiaGenAIAdapter.generate` 解码图片前校验每个 artifact 的 `finishReason`；非 `SUCCESS` 时抛出非重试 `AdapterError(SERVICE_ERROR)`。
- 缺失 `finishReason` 时保持兼容，继续解码；大小写不敏感。
- 删除 `test_nvidia_adapter_rejects_failed_finish_reason` 的 `xfail(strict=True)`。
- 更新 `docs/testing/phase-a-report.md` 的已知缺陷记录。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

无。此修复让实现回到 `provider-registry` 已有的"NVIDIA 上游拒绝或无可用图片时返回安全错误"要求，不改变契约；因此 `skip_specs: true`。

## Impact

- `backend/app/providers/adapters.py`
- `backend/tests/test_nvidia_adapter_errors.py`
- `docs/testing/phase-a-report.md`
- 不涉及 API schema、数据库、前端或外部依赖
