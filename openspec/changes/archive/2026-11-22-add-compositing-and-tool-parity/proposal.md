## Why

当前编辑器已具备 26 个工具与 WebGL2/pyvips 双端调色管线，但仍存在三处合成断点：1）`extract_object_to_layer`、`select_region_by_prompt`、`outpaint_and_upscale` 与画布内“导入图片为新图层”缺少直接 UI 入口；2）`LayerNode` 缺少混合模式与持久化非破坏性图层蒙版，导致抠图与光影图层无法自然融合；3）局部重绘（`inpaint`）直接覆盖整图且无色彩匹配，扩图（`outpaint_and_upscale`）会拍平所有图层。补齐这些能力后，用户无需导出到 Photoshop 即可在工作室内完成完整的非破坏性修图合成闭环。

## What Changes

- **全量 AI 工具暴露与画布内多图导入**：
  - 在 `AiToolsPanel` 补齐 `select_region_by_prompt`、`extract_object_to_layer`、`outpaint_and_upscale` 与 `generate_image` 的直接入口，遵循能力感知与禁用提示契约。
  - 编辑器内支持上传本地图片作为新栅格图层（复用 `POST /api/assets/upload` 与 `PATCH /api/sessions/{id}`，并在服务端校验新引用资产归属当前用户）；`select-candidate` 支持 `mode: "replace" | "insert_layer"`，允许将生成候选图插入为新图层而非覆盖整份文档。
- **非破坏性图层混合模式与 Alpha 蒙版**：
  - 扩展 `LayerNode`（`LayerDocument` v1.0 向后兼容）增加 `blend_mode`（`normal | multiply | screen | overlay | soft_light`）、`mask_asset_id` 与 `mask_inverted`。
  - 前端 Konva/WebGL2 渲染与后端 `pyvips` 导出同步实现混合模式与蒙版合成；`ToolRegistry` 新增 `set_blend_mode` 与 `apply_layer_mask` 两个 `SYNC_DOCUMENT` 工具（工具总数由 26 增至 28），Inspector 图层面板提供混合模式切换与“从选区绑定/清除蒙版”操作。
- **局部重绘融合与扩图非破坏性修复**：
  - `erase_selection` / `replace_selection` 完成后，按选区蒙版（带边缘羽化）生成独立 `object` 补丁图层并继承源图层 `transform`，同时自动计算生成区域与周边底图的色彩统计差，写入新图层的初始 `ColorAdjustments`（用户可通过 `ScrubberSlider` 微调或归零）。
  - `outpaint_and_upscale` 保留原有前景与文字图层并按扩展偏移量平移坐标，不再拍平文档树。

## Capabilities

### New Capabilities

- `layer-compositing`: 定义非破坏性图层混合模式、持久化图层 Alpha 蒙版、画布内图片图层导入与局部重绘自动色彩匹配契约。

### Modified Capabilities

- `core-data-contract`: 扩展 `LayerNode` 的 `blend_mode`、`mask_asset_id`、`mask_inverted` 字段及向后兼容序列化约束。
- `canvas-and-webgl`: 增加混合模式与图层蒙版的前端实时渲染、画布内导入图片图层及 Inspector 合成控件要求。
- `ai-tool-entries`: 补齐 `select_region_by_prompt`、`extract_object_to_layer`、`outpaint_and_upscale`、`generate_image` 直接入口与候选图插入图层模式。
- `tool-registry-and-dag-planner`: 在 `ToolRegistry` 中注册 `set_blend_mode` 与 `apply_layer_mask` 同步工具并纳入规划器签名。
- `async-pipeline-and-provider`: 更新 `inpaint` 补丁图层色彩匹配与 `outpaint_and_upscale` 保留多图层结构的 Worker 行为，以及 `select-candidate` 插入图层模式。

## Impact

- **后端**：`backend/app/schemas/layer_doc.py`、`backend/app/schemas/session.py`、`backend/app/tools/defs.py`、`backend/app/api/sessions.py`、`backend/app/services/plan_svc.py`、`backend/app/services/render_svc.py`、`backend/app/worker/worker.py`。
- **前端**：`pnpm gen:api` 同步 OpenAPI SDK；`frontend/src/features/ai-tools/AiToolsPanel.tsx`、`frontend/src/features/inspector/Inspector.tsx`、`frontend/src/features/canvas/RasterLayerNode.tsx`、`frontend/src/features/canvas/CandidateDrawer.tsx`、`frontend/src/pages/editor/StudioEditorPage.tsx`。
