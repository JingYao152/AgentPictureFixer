## Why

电商换景、IP/人物一致性与风格迁移是商业修图最高频的需求，但当前生成与重绘工具无法把画布上的多个图层作为参考条件传给多模态模型；同时，专业设计师在 `decompose_layers` 拆出可编辑文字与前景图层后，无法导出为分层 PSD 进 Photoshop 精修，也无法导入现有 PSD 让 Agent 批量改字或调色。打通“多图参考工作流 + 分层 PSD 双向互通”将直接放大现有拆层与多模态编辑能力。

## What Changes

- **多图参考与 `@layer` 图层引用工作流**：
  - `LayerNode.role` 扩展 `"reference"`（`base | subject | background | object | text | reference`），支持将画布图层标记为参考图（即使隐藏也可被引用）。
  - `generate_image`、`replace_selection`、`replace_background` 的 `ToolSpec` 新增可选 `reference_layer_ids`（最多 4 个图层）；`BaseVisionProvider` / `CloudAPIProvider` / `DashScopeAdapter` / `FalAdapter` 透传 `reference_images` 多图条件，不支持多图参考的适配器显式报错而非静默丢弃。
  - `agent-context-window` 与规划器支持解析 `@图层名` 或跨图层自然语言指代并绑定 `reference_layer_ids`；前端 `AiToolsPanel` 与 `AgentBar` 支持勾选参考图层或 `@` 补全。
- **分层 PSD 双向互通（导入与导出）**：
  - `POST /api/sessions/{session_id}/export` 的 `ExportFormat` 扩展 `"psd"`，将 `LayerDocument` 的 `raster`（含位置、缩放、旋转、透明度、混合模式、蒙版）与 `text` 图层导出为标准分层 `.psd` 文件。
  - 新增 `POST /api/sessions/import-psd`（或扩展上传入口）解析 `.psd` 文件，提取画布尺寸、栅格图层资产与可编辑文字图层，直接创建带完整图层树的 `EditSession` 与 `Revision 0`。
  - 前端 `ExportModal` 增加 `PSD` 格式选项，`UploadDropzone` 支持 `.psd` 拖拽导入。

## Capabilities

### New Capabilities

- `multi-reference-workflow`: 定义 `reference` 图层角色、多图参考条件透传、`@layer` 引用解析与不支持多图参考时的显式失败契约。

### Modified Capabilities

- `core-data-contract`: 扩展 `LayerNode.role` 支持 `"reference"`。
- `tool-registry-and-dag-planner`: 为 `generate_image`、`replace_selection`、`replace_background` 增加 `reference_layer_ids` 参数校验。
- `provider-registry`: 扩展 `BaseVisionProvider` 与适配器对 `reference_images` 的能力声明与显式校验。
- `agent-context-window`: 支持 `@图层名` 与跨图层参考指代解析。
- `cloud-models-sam-and-export`: 扩展单图导出支持分层 `psd` 格式。
- `auth-and-storage`: 增加分层 `.psd` 导入创建会话与图层资产的接口契约。

## Impact

- **后端**：`backend/app/schemas/layer_doc.py`、`backend/app/tools/defs.py`、`backend/app/providers/base.py`、`backend/app/providers/cloud_provider.py`、`backend/app/providers/dashscope_adapter.py`、`backend/app/providers/adapters.py`、`backend/app/agent/context_window.py`、`backend/app/api/export.py`、`backend/app/services/psd_svc.py`（新增，基于 `psd-tools` / `pytoshop`）、`backend/app/api/sessions.py`。
- **前端**：`pnpm gen:api` 同步 SDK；`frontend/src/features/export/ExportModal.tsx`、`frontend/src/pages/workspace/UploadDropzone.tsx`、`frontend/src/features/agent-bar/AgentBar.tsx`、`frontend/src/features/ai-tools/AiToolsPanel.tsx`。
