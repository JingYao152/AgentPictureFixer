## Why

选区是“修图”的核心交互，但当前 `POST /segment-point` 用 pyvips 画了一个固定半径椭圆，`BrushMaskLayer` 组件从未挂载，选区也不持久化。用户无法精确选中对象，Agent 的 `erase_selection` / `replace_selection` / `inpaint` 工具也拿不到真实 mask。

## What Changes

- `segment-point` 改为调用真实 SAM-2（通过 provider 的 `segment` 任务），支持正点、负点与多点点选。
- 将 `BrushMaskLayer` 挂载进 `CanvasStage`，`Toolbox` 增加笔刷工具；支持画笔/橡皮、1–100px 半径、清除与反选。
- 选区状态（active mask asset、绑定 revision、操作栈）持久化到 Redis，支持选区级撤销/重做。
- 选区与 Agent 衔接：`erase_selection`、`replace_selection`、`inpaint` 自动读取当前选区 mask，无需前端手工传 `mask_asset_id`。
- 前端增加选区 overlay（半透明填充 + marching ants）与应用/取消操作。

## Capabilities

### New Capabilities

无新增能力；本次变更补齐现有选区契约的实现。

### Modified Capabilities

- `cloud-models-sam-and-export`: 点选与笔刷选区要求从占位实现升级为真实 SAM-2、选区持久化、撤销/重做与 Agent 自动衔接。
- `canvas-and-webgl`: 新增笔刷工具、选区 overlay 与选区级撤销/重做要求。

## Impact

- `backend/app/api/segmentation.py`
- `backend/app/providers/`（`segment` 任务）
- `backend/app/services/`（选区 Redis 服务）
- `frontend/src/features/canvas/BrushMaskLayer.tsx`、`CanvasStage.tsx`
- `frontend/src/features/layout/Toolbox.tsx`
- `frontend/src/stores/useViewportStore.ts`（brush 状态）
- `frontend/src/features/canvas/useDocumentHistory.ts`（选区历史）
