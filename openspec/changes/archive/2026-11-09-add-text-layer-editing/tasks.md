## 1. 后端工具契约

- [x] 1.1 在 `tools/defs.py` 增加 `AddTextLayerParams` / `UpdateTextLayerParams` 与两个 `SYNC_DOCUMENT` ToolSpec；验证：`cd backend && uv run pytest tests/test_tools.py -q`，注册表总数为 23（14 SYNC + 9 ASYNC）。
- [x] 1.2 在 `plan_svc._apply_sync_tool` 实现两个分支；验证：`tests/test_sync_document_tools.py` 覆盖新增文字层、更新文本 / 字体 / 字号 / 颜色、拒绝 raster 图层。
- [x] 1.3 规划器提示词或工具描述体现文字能力；验证：`tests/test_planner.py` 断言工具签名包含两个文字工具。
- [x] 1.4 为 `font_color` 增加 hex / rgba 校验，`font_family` 使用 `min_length=1`；验证：`tests/test_schemas.py` 覆盖非法颜色与空字体族拒绝。
- [x] 1.5 `update_text_layer` 使用 `model_dump(exclude_unset=True)`，只写显式提供的字段；验证：只改字号时文本、颜色、字体族保持不变。
- [x] 1.6 `build_canvas_context` 为 text 图层追加截断后的 `text_content`；验证：`tests/test_planner.py` 断言摘要包含文字内容。

## 2. 前端文档状态

- [x] 2.1 在 `useDocumentHistory` 增加 `addTextLayer` / `updateTextLayer` / `removeEmptyTextLayer`；验证：`frontend/src/features/canvas/__tests__/useDocumentHistory.test.tsx` 覆盖一次操作一条 history。
- [x] 2.2 增加 en / zh-CN 文案（工具名、默认文本、检查器标签、字体列表）；验证：`pnpm typecheck` 与 i18n key 测试通过。
- [x] 2.3 扩展 `StudioEditorPage.handleUpdateLayer`（或新增 `onUpdateTextLayer`）处理 `text_content` / `font_family` / `font_size` / `font_color`；验证：Inspector 文字修改能写入文档并进入 history。

## 3. 画布交互

- [x] 3.1 Text 工具点击画布创建文字层并选中；验证：组件测试断言 `stage.getRelativePointerPosition()` 写入 `transform.x/y`，图层 kind / role 正确。
- [x] 3.2 新增 `TextEditOverlay`：DOM textarea 覆盖、字体 / 字号 / 颜色跟随、Enter 提交、Shift+Enter 换行、Esc 取消、失焦提交；验证：组件测试覆盖提交 / 取消 / IME `isComposing`。
- [x] 3.3 双击已有文字层进入编辑；验证：组件测试断言双击后覆盖层出现且草稿等于图层内容。
- [x] 3.4 覆盖层在 100% / 200% / fit 缩放下位置正确；验证：组件测试或 Playwright 截图断言边界误差 ≤ 1px。
- [x] 3.5 创建 / 键入走 `updatePreview`，提交 `commitPreview`，取消或空文本 `discardPreview`；验证：一次编辑只增加一条 history。
- [x] 3.6 覆盖层匹配图层旋转 / 缩放 / 翻转，并在编辑时隐藏底层 Konva 文本；验证：组件测试断言样式与可见性。
- [x] 3.7 提交后切回 Select 工具并保持图层选中；验证：组件测试断言 `activeTool === "select"` 且 `selectedLayerId` 不变。

## 4. Inspector 与图层列表

- [x] 4.1 Inspector 在 `activeLayer.kind === "text"` 时显示文字区（内容 / 字体 / 字号 / 颜色）；验证：组件测试断言控件值与更新回调。
- [x] 4.2 非文字层或未选中时隐藏文字区；验证：组件测试。
- [x] 4.3 图层列表显示文字层标识；验证：组件测试断言 badge / 图标。

## 5. 导出与端到端

- [x] 5.1 后端导出保真：构造含 `add_text_layer` 默认文字层的文档，导出后断言文字像素 / 尺寸 / 颜色；验证：`cd backend && uv run pytest tests/test_export_fidelity.py -q`。
- [x] 5.2 Playwright 冒烟：进入编辑器 → Text 工具点击 → 输入中文 → 提交 → 导出；验证：下载文件可解码且包含文字区域。
- [x] 5.3 撤销 / 重做：创建后撤销应移除文字层，编辑后撤销应恢复原文案；验证：Vitest 用例。
- [x] 5.4 导出端把 `system-ui` 映射为 `sans`，并验证运行时 CJK 字体可用；验证：中文文字导出用例不出现方框，部署文档记录字体依赖。

## 6. 验证

- [x] 6.1 后端门禁：`cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`。
- [x] 6.2 前端门禁：`cd frontend && npx @biomejs/biome check --write src && pnpm typecheck`。
- [x] 6.3 在下方映射表记录每个 spec scenario 对应的测试名。

## Scenario → Test Mapping

| Scenario | Test |
| --- | --- |
| Tool registration and argument schema retrieval | `test_tools.py::test_registry_has_23_tools` |
| Invalid tool argument rejection | `test_tools.py::test_text_tool_param_validation` |
| Text layer tools are registered | `test_tools.py::test_text_tools_registered` |
| Text update rejects a raster layer | `test_sync_document_tools.py::test_update_text_layer_rejects_raster` |
| Text instruction produces a text tool step | `test_planner.py::test_text_instruction_plan` |
| Text layer content is visible to the planner | `test_planner.py::test_canvas_context_includes_text_content` |
| Text layer round-trip | `test_schemas.py::test_text_layer_round_trip` |
| Invalid text attributes rejected | `test_schemas.py::test_invalid_text_attributes_rejected` |
| Create a text layer | `useTextEditing.test.tsx::creates a text layer at the clamped canvas point and selects it`, `e2e/text-layer.spec.ts` |
| Edit an existing text layer | `TextEditOverlay.test.tsx::commits_edit on Enter and reports the typed value`, `e2e/text-layer.spec.ts` (double-click) |
| Cancel an inline edit | `TextEditOverlay.test.tsx::escape_cancels without committing on blur`, `useTextEditing.test.tsx::escape_cancels leaves the document and tool untouched` |
| Undo a text edit | `useDocumentHistory.test.tsx::undo_text_edit restores the previous content` |
| Empty text layer removal | `useDocumentHistory.test.tsx::empty_text_layer_removed drops a blank layer as one entry`, `useTextEditing.test.tsx::commits an empty new layer as a discarded preview` |
| Persistence | `useDocumentHistory.test.tsx::text_edit_persists through the debounced session save`, `e2e/text-layer.spec.ts` (session reload poll) |
| Text layer rendering | `test_export_fidelity.py::test_text_layer_renders_visible_pixels`, `test_export_fidelity.py::test_tool_created_text_export` |
| Overlay matches the layer transform | `TextEditOverlay.test.tsx::overlay_matches_transform positions and styles the textarea`, `TextEditOverlay.test.tsx::positions the overlay at 100% and fit zoom levels` |
| Commit returns to Select | `useTextEditing.test.tsx::commit_returns_to_select and keeps the layer selected` |
| Text section visible | `Inspector.test.tsx::text_section_visible for a text layer` |
| Text section hidden for raster layers | `Inspector.test.tsx::text_section_hidden_for_raster` |
| Inspector edit updates the document | `Inspector.test.tsx::text_controls_update_layer through the existing update path` |
| Curated font list | `Inspector.test.tsx::font_list_is_curated` |
| Single export includes tool-created text | `test_export_fidelity.py::test_tool_created_text_export` |
| Batch export includes text layers | `test_export.py::test_batch_export_with_text_layer` |
| CJK text exports (font dependency) | `test_export_fidelity.py::test_cjk_text_exports_ink`, `e2e/text-layer.spec.ts` |
| system-ui maps to Pango sans | `test_export_fidelity.py::test_system_ui_font_maps_to_sans` |
