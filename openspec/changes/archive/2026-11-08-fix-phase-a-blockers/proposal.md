## Why

Phase A 端到端测试发现两个既有产品缺陷，阻塞真实生图与部分 Mock 任务：

1. **P0**：ARQ worker 的 `generate_image` 分支调用 `provider.run_task` 时未传 `width` / `height`，真实适配器直接抛 `TypeError`，所有真实文生图必然失败。
2. **P1**：`MockVisionProvider.inpaint` / `relight` 用 3 元素向量乘以图像；输入为 RGBA（4 band）时 pyvips 报 `linear: vector must have 1 or 4 elements`，导致局部消除、局部替换、换背景失败。

## What Changes

- `worker.py` 的 `generate_image` 从 `input_params` 读取 `width` / `height`（默认 1024），并传给 `provider.run_task`。
- 不解析 `aspect_ratio`，该缺陷仍由 Phase A 的 xfail 用例跟踪。
- `MockVisionProvider` 增加按 band 数选择线性系数的 helper：1 band 用标量，3 band 用 RGB，4 band 补 alpha=1.0。
- 新增回归测试：worker 透传宽高；RGBA 图像可完成 inpaint / relight。
- 修复后重跑 Phase A 的 Mock 管线与真实生成 E2E。

## Capabilities

### New Capabilities

无。两个缺陷都是对既有 `async-pipeline-and-provider` 契约的恢复，不新增行为；`skip_specs: true`。

### Modified Capabilities

无。

## Impact

- `backend/app/worker/worker.py`
- `backend/app/providers/mock_provider.py`
- `backend/tests/test_worker.py`、`backend/tests/test_providers.py`
- 不涉及 API schema、数据库迁移、前端或依赖变更。
