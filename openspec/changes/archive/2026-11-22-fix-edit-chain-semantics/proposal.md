## Why

2026-11-22 用真实图片和真实 provider 跑完整链路时，计划与工具都显示 `succeeded`，但“自然语言去人物”和“去背景”的导出结果与原图几乎一致。根因不是模型能力不足，而是契约在实现里被悄悄改了语义：空掩码被当成全选、重绘丢失用户指令、抠图结果被原 base 层盖住。

现有规格已经要求“不支持 prompt 的分割必须报错而不是返回占位掩码”“背景修复不得保留主体像素”，实现与规格不一致。需要用一次以真实链路验收为准的修复，让“成功”重新意味着产物正确。

## What Changes

- **掩码语义统一**：生产掩码是 `RGB=255 + alpha=选区`（`normalize_mask_bytes`）。DashScope 重绘按 alpha 读取；alpha 全 0 的选区在调用 provider 前失败为 `selection.empty`，不得再被当成整图选中并合成整图。
- **文本选区落地**：budget profile 下由 VLM 对源图输出目标 bbox，再转成 SAM positive points；VLM 无法定位时返回 `selection.grounding_failed`，不得提交空选择。支持 prompt 分割的 provider 仍走原路径。
- **去物指令透传**：`EraseSelectionParams` 增加可选 `prompt`；规划器把用户指令填入 `erase_selection` / `replace_selection`；worker 不再使用无意义的默认 `"seamless inpaint"`。
- **去背景可见结果**：`remove_background` 成功后把源 base 层置为 `visible=false`（非破坏性，保留图层可恢复）；源层 locked 时按 `layer.locked` 拒绝，不修改文档。
- **超时预算对齐**：`erase_selection`、`replace_selection`、`inpaint` 的工具 deadline 覆盖 provider timeout × (retries + 1) + 退避 + 处理余量；新增配置测试防止再次倒挂。
- **OCR / 拆层视觉保真**：OCR 文字层采样源文字颜色并按 bbox 高度估算字号，字体无法匹配时使用文档化的 fallback；拆层背景修复对主体掩码做膨胀与边缘羽化，消除主体周围的黑洞与黑边。
- **错误码**：新增稳定错误码 `selection.empty` 与 `selection.grounding_failed`，接入错误目录、API 响应与前端本地化。

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `async-pipeline-and-provider`: 掩码通道语义、空选区拒绝、工具 deadline 与 provider 重试预算的一致性、拆层背景修复的边缘质量。
- `cloud-models-sam-and-export`: 文本描述选区改为 VLM 定位 + SAM 点选；OCR 创建的文字层保留源颜色与近似字号。
- `tool-registry-and-dag-planner`: `erase_selection` 新增 prompt 参数并由规划器透传；空选区在派发与执行两处失败。
- `core-data-contract`: 派生抠图层替换可见结果时通过 `visible=false` 隐藏源层，而不是删除图层。
- `error-contract`: 新增 `selection.empty` 与 `selection.grounding_failed`。

## Impact

- 后端：`app/providers/dashscope_adapter.py`、`app/providers/local_cv_adapter.py`、`app/worker/worker.py`、`app/tools/defs.py`、`app/agent/plan.py`、`app/agent/planner.py`、`app/core/config.py`、`app/core/errors.py`、`app/services/image_svc.py`、`app/services/ocr_svc.py`、`app/services/selection_svc.py`。
- 前端：新增错误码的本地化文案；无布局或交互结构变更。
- 测试：`tests/test_dashscope_adapter.py`（alpha 掩码）、`tests/test_local_cv_adapter.py`、`tests/test_selection.py`、`tests/test_worker_e2e.py`、`tests/e2e/` 真实链路回归；新增一项 deadline 预算配置测试。
- 文档：`docs/real-provider-testing.md` 记录本次真实链路修复后的验收结果。
- 兼容性：`EraseSelectionParams.prompt` 为可选字段，旧客户端与既有计划保持有效；`remove_background` 的可见结果变化属于行为修复，不新增路由。
