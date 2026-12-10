## Why

`extract_object_to_layer` 与 `select_region_by_prompt` 已在 ToolRegistry 注册为 `ASYNC_WORKER`，但 worker 没有对应分支，会落入默认完成分支：什么都不做却返回 100% succeeded。`replace_background` 被直接当作 `relight` 处理，`outpaint_and_upscale` 只做放大、忽略 `target_width` / `target_height` / `prompt`。用户看到成功，画布却没有正确变化；Agent 规划也会被这些假成功误导。

## What Changes

- 为 `select_region_by_prompt` 增加 worker 分支：文本引导分割 → 保存 mask Asset → 写入当前 revision 的选区状态（Redis）；不创建新 Revision。
- 为 `extract_object_to_layer` 增加 worker 分支：显式 mask → 当前选区 → 文本引导分割依次解析；从源图层抠出对象为新 Asset / 新图层（role `object`），并在新 revision 中从源图层扣掉该区域；已经是独立 object 图层的源图层拒绝重复提取。
- `LayerNode` 新增可选 `source_hash`（源资产 + mask 的稳定哈希），用于提取幂等：重复提取同一区域时返回既有图层，不重复出新层。
- 修正 `replace_background` 语义：前景抠图（`REMOVE_BACKGROUND`）→ 按 prompt 生成整幅新背景（`GENERATE`）→ 合成；前景层替换为抠图资产，新背景层置于最底层；不再走 `RELIGHT`。
- 修正 `outpaint_and_upscale` 语义：按 `target_width` / `target_height` 扩展画布并生成边界 mask，用 `INPAINT` + prompt 补全新区域，再按 `scale` 超分；最终画布尺寸为 target × scale，且必须不超过 `LayerDocument` 的 8192 画布上限。
- 在 `execute-tool` 入队前用 ToolSpec schema 校验工具与参数；未知工具、`SYNC_DOCUMENT` 工具与非法参数直接拒绝，不创建 ToolRun。
- 提取出的 object 图层继承源图层的 transform、opacity 与 11 项调色；源图层为 text 或无 asset 时拒绝提取。
- 所有分支发布单调 0–100 的 SSE progress，并在 `result_data` 记录 provider provenance 与新 revision；未实现的 `ASYNC_WORKER` 工具改为显式失败（`TASK_EXECUTION_FAILED`），禁止默认成功。
- 新增每个工具的 worker 测试：图层 / 选区 / Revision 语义、失败路径、strict 模式与 SSE 事件。

## Capabilities

### New Capabilities

无新增能力；本次变更补齐现有工具与 worker 的执行语义。

### Modified Capabilities

- `tool-registry-and-dag-planner`: 新增“每个 `ASYNC_WORKER` 工具必须有显式执行路径，未处理工具必须失败”的要求，以及四个工具的参数语义。
- `async-pipeline-and-provider`: 更新 worker 处理器清单与组合管线语义（换背景、扩图、选区、抠层）。
- `cloud-models-sam-and-export`: 新增文本引导选区（`select_region_by_prompt`）的选区持久化与 Agent 衔接要求。
- `core-data-contract`: `LayerNode` 新增可选 `source_hash`，用于提取幂等校验。

## Impact

- `backend/app/worker/worker.py`（四个工具分支、默认分支失败化、进度事件）
- `backend/app/schemas/layer_doc.py`（`source_hash`）与 `pnpm gen:api`
- `backend/app/services/selection_svc.py`（复用 `SelectionService.commit`）
- `backend/app/tools/defs.py`（如参数语义需要收紧）
- `backend/tests/test_worker.py`、`test_schemas.py`、`test_selection.py`、`test_export_fidelity.py`
- 前端生成的 `LayerNode` 类型新增可选字段，无需产品代码改动
- 依赖 `add-real-vision-task-providers` 提供的 `segment` prompt 契约；在 mock / hybrid 模式下仍可离线验证
