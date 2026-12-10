## Why

审查确认多处"控件存在但行为不生效"：缩放/旋转手柄只改变 Konva 节点，不写回 `LayerDocument`，刷新即弹回；Compare 只跳过调色，不还原整份文档；`aspect_ratio` 只存进 `ToolRun.input_params`，Worker 永远按默认 1024×1024 生成；拆层直接 `layers = [bg, fg]`，清空既有文字/对象层；`relight`/`upscale` 处理器已实现但未注册为工具，Agent 与 API 都无法触发；计划完成后卡片关不掉；规划兜底会把未识别指令当成"生成一张新图"；多个 ToolSpec 参数被忽略；Mock 结果被当作真实选区或图层提交。另有导出无进度、计划失败无原因、Provider 能力不可见、空状态与原生弹窗、裁剪无比例预设等产品级缺口。

这些问题不新增能力，但直接决定用户能否信任编辑器。本变更集中修复，避免继续在错误的基础上叠加功能。

## What Changes

- 变换提交：`onTransformEnd` 将 `scale_x/scale_y/rotation` 写回文档并产生一条撤销记录；Compare 还原 Revision 0 的整份文档。
- `aspect_ratio` 在生图与选图路径真正生效（换算宽高），候选尺寸、画布尺寸与请求一致。
- 拆层保留既有文字/对象层，只替换源层；成层补齐背景修补语义。
- 将 `relight`/`upscale` 注册为 `ASYNC_WORKER` 工具（仅 Agent/API 可达，不新增直接 UI 入口），使已实现的 handler 不再不可达。
- 参数契约修复：`layer_id`、`source_asset_id` 生效；`CreatePlanRequest.base_revision_id` 与 `ConfirmPlanRequest.modified_steps` 要么生效要么从合同移除；删除/改透明度/切换可见性必须尊重 `layer.locked`。
- 规划兜底只处理可确定的规则；未识别的编辑指令返回安全错误，不再回落成文生图。
- Mock 可信度：选择/拆层类工具在 mock 源时明确失败或持久标注；前端展示 `/api/providers/capabilities`，用户可预知哪些任务会走 Mock。
- 计划卡：completed/failed 状态可关闭且不调用 cancel；失败展示原因；取消只对活跃计划可用。
- 产品打磨：导出进度、裁剪比例预设（1:1/4:5/9:16/16:9）、空状态、替换原生 `alert/confirm`、导出 quality 生效。
- 渐进式资产渲染：session 响应下发图层资产的 blurhash，画布真正使用占位图。

**BREAKING**: 移除 `CreatePlanRequest.base_revision_id` 与 `ConfirmPlanRequest.modified_steps`；工具注册表从 23 个工具增至 25 个（新增 `relight`、`upscale`）。需要重新生成前端 SDK。

## Capabilities

### New Capabilities

无新增能力；本变更让既有声明与实际行为一致。

### Modified Capabilities

- `canvas-and-webgl`: 变换必须写回文档并入历史；Compare 还原 Revision 0；裁剪比例预设；blurhash 渐进渲染真正生效。
- `async-pipeline-and-provider`: `aspect_ratio` 生效；拆层保留无关图层；Mock 结果不得伪装成真实选区/图层。
- `tool-registry-and-dag-planner`: 新增 `relight`/`upscale` 工具；参数必须生效或被移除；锁定图层受保护；兜底不得把未识别指令变成生图；计划卡关闭语义。
- `cloud-models-sam-and-export`: 导出 quality 生效并展示进度；Mock 来源可见。
- `provider-registry`: Provider 能力报告必须在编辑器内可见。
- `studio-layout`: 取消/完成后的计划卡可关闭，空状态与原生弹窗替换为 HIG 组件。
- `error-contract`: 新增未识别编辑指令、锁定图层受保护、Mock 不可用等稳定错误码。

## Impact

- 前端：`LayerTransformer.tsx`、`RasterLayerNode.tsx`、`TextLayerNode.tsx`、`useDocumentHistory.ts`、`StudioEditorPage.tsx`、`PlanReviewCard.tsx`、`ExportModal.tsx`、`WorkspacePage.tsx`、`SessionCard.tsx`、`CanvasStage.tsx`、`Toolbox.tsx`。
- 后端：`app/tools/defs.py`、`app/agent/graph.py`、`app/agent/plan.py`、`app/worker/worker.py`、`app/api/sessions.py`、`app/api/plans.py`、`app/schemas/session.py`、`app/schemas/plan.py`。
- 测试：transform 持久化与撤销、Compare 全量还原、aspect ratio、拆层保留图层、参数生效/移除、plan 卡关闭、mock 标注、导出 quality/进度。
