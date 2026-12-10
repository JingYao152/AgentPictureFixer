## Why

`LayerNode` 已支持 `kind="text"`、字体、字号、颜色，导出服务也已经能渲染文字层，前端 `TextLayerNode` 与 Toolbox 的文字按钮都存在；但没有任何创建或编辑文字层的入口：点击文字工具不生效，文字层只能来自后端构造的文档，用户无法添加标题、字幕或水印。文字能力目前是“渲染有了、操作没有”的半成品。

## What Changes

- ToolRegistry 新增两个 `SYNC_DOCUMENT` 工具：`add_text_layer`（文本、字体、字号、颜色、位置）与 `update_text_layer`（按 `layer_id` 更新文本 / 字体 / 字号 / 颜色）。工具总数从 21 变为 23（14 SYNC + 9 ASYNC）。
- `plan_svc` 的同步工具执行器实现这两个工具；Agent 规划可以直接创建 / 修改文字层并生成新 Revision。
- 前端文字工具：选择 Text 后在画布点击即创建文字层并进入内联编辑；双击已有文字层进入编辑；编辑提交后切回 Select 工具并保持图层选中。
- 新增 `TextEditOverlay`（DOM textarea 覆盖在 Konva 文字上，匹配位置 / 缩放 / 旋转 / 字体度量，支持 Enter 提交、Shift+Enter 换行、Esc 取消、失焦提交）；草稿走 `updatePreview`，提交走 `commitPreview`，一次编辑只产生一条 history。
- 扩展 Editor 的 `handleUpdateLayer`（或新增 `onUpdateTextLayer`），让 Inspector 的文字字段真正写入文档；`update_text_layer` 只更新显式提供的字段，避免覆盖未修改属性。
- `build_canvas_context` 增加文字层内容摘要（截断），让 Agent 能定位要修改的文字层。
- Inspector 新增文字属性区：内容、字体族（固定白名单）、字号、颜色；复用现有 `onUpdateLayer`。
- 图层列表显示文字层类型标识；提交后空文字层被删除，避免留下不可见空层。
- 补充 en / zh-CN 文案；补充后端工具 schema 与 plan 执行测试、前端创建 / 编辑 / 撤销测试、导出文字层保真测试。
- `font_color` 增加 hex / rgba 校验；导出端把 `system-ui` 映射为 `sans`，并验证 CJK 字体在运行时的可用性。

## Capabilities

### New Capabilities

无新增能力；本次变更扩展现有文档、画布与工具契约。

### Modified Capabilities

- `tool-registry-and-dag-planner`: 工具总数 21 → 23，新增文字工具契约、规划签名与同步执行要求。
- `core-data-contract`: 明确文字层的创建默认值与可编辑字段约束。
- `canvas-and-webgl`: 新增文字工具的创建、内联编辑、撤销与持久化行为。
- `studio-layout`: Inspector 文字属性区的布局与控件要求。
- `cloud-models-sam-and-export`: 导出必须渲染工具创建的文字层（在现有文字导出要求上补充创建路径验收）。

## Impact

- `backend/app/tools/defs.py`（两个 ToolSpec 与参数 schema）
- `backend/app/services/plan_svc.py`（同步执行分支）
- `backend/tests/test_tools.py`、`test_sync_document_tools.py`、`test_export_fidelity.py`
- `frontend/src/features/canvas/{CanvasStage,TextLayerNode,LayerRenderer}.tsx`、新增 `TextEditOverlay.tsx`
- `frontend/src/features/inspector/Inspector.tsx`
- `frontend/src/features/canvas/useDocumentHistory.ts`（`addTextLayer` / `updateTextLayer`）
- `frontend/src/pages/editor/StudioEditorPage.tsx`（接线）
- `frontend/src/i18n/locales/{en,zh-CN}.json`
- 无数据库迁移；工具契约不进入 OpenAPI 响应，无 `pnpm gen:api` 变更
