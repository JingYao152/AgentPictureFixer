## 1. 数据契约与工具注册表

- [x] 1.1 在 `backend/app/schemas/layer_doc.py` 为 `LayerNode` 增加 `blend_mode`、`mask_asset_id`、`mask_inverted` 字段（保持 `schema_version="1.0"` 向后兼容），并在 `backend/app/schemas/session.py` 为 `SelectCandidateRequest` 增加 `mode: Literal["replace", "insert_layer"] = "replace"`，运行 `just gen-api` 同步前端 SDK。验证：`cd backend && uv run pyright && uv run pytest tests/test_layer_doc.py -q`。
- [x] 1.2 在 `backend/app/tools/defs.py` 注册 `set_blend_mode` 与 `apply_layer_mask` 两个 `SYNC_DOCUMENT` 工具，并在 `backend/app/services/plan_svc.py` 的 `apply_sync_tool_to_document` 实现对应文档变更逻辑。验证：`cd backend && uv run pytest tests/test_tool_registry.py tests/test_sync_document_tools.py -q`。

## 2. 后端合成、资产校验与 Worker 融合

- [x] 2.1 在 `backend/app/api/sessions.py` 的 `update_session` 中校验新增 `asset_id` 与 `mask_asset_id` 的用户归属，并在 `select_candidate` 实现 `mode="insert_layer"` 分支。验证：`cd backend && uv run pytest tests/test_sessions.py -q`。
- [x] 2.2 在 `backend/app/services/render_svc.py` 实现 `blend_mode`（`normal`/`multiply`/`screen`/`overlay`/`soft_light`）与 `mask_asset_id`/`mask_inverted` 合成渲染，并在 `backend/app/api/export.py` 加载蒙版资产字节。验证：`cd backend && uv run pytest tests/test_export_fidelity.py -q`。
- [x] 2.3 在 `backend/app/worker/worker.py` 更新 `_run_inpaint`（输出羽化蒙版 `object` 补丁图层并计算色彩匹配初始 `ColorAdjustments`）与 `_run_outpaint_and_upscale`（保留原有前景与文字图层并平移缩放坐标）。验证：`cd backend && uv run pytest tests/test_worker_tools.py -q`。

## 3. 前端渲染、工具暴露与交互闭环

- [x] 3.1 在 `frontend/src/features/canvas/RasterLayerNode.tsx` 与 `TextLayerNode.tsx` 实现 `blend_mode` 与 `mask_asset_id`/`mask_inverted` 实时渲染，并在 `frontend/src/features/inspector/Inspector.tsx` 图层面板增加混合模式选择、蒙版绑定/反转/清除与“导入图片图层”入口。验证：`cd frontend && pnpm typecheck && pnpm test src/features/inspector/__tests__/Inspector.test.tsx src/features/canvas/__tests__/useDocumentHistory.test.tsx`。
- [x] 3.2 在 `frontend/src/features/ai-tools/AiToolsPanel.tsx` 补齐 `generate_image`、`select_region_by_prompt`、`extract_object_to_layer`、`outpaint_and_upscale` 入口，并在 `frontend/src/features/canvas/CandidateDrawer.tsx` 与 `StudioEditorPage.tsx` 接入“插入为新图层”操作。验证：`cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test src/features/ai-tools/__tests__/AiToolsPanel.test.tsx`。

## 4. 端到端与全量回归验收

- [x] 4.1 补充混合模式/蒙版导出、画布内导入图层、候选图插入图层与全量 AI 工具入口的 E2E 用例并运行全量校验。验证：`just verify` 与 `cd frontend && pnpm exec playwright test e2e/studio.spec.ts`。
