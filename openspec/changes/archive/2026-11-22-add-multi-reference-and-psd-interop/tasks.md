## 1. 多图参考契约与 Provider 路由

- [x] 1.1 在 `backend/app/schemas/layer_doc.py` 扩展 `LayerNode.role` 支持 `"reference"`，在 `backend/app/tools/defs.py` 为 `GenerateImageParams`、`ReplaceSelectionParams`、`ReplaceBackgroundParams` 增加 `reference_layer_ids`（最多 4 项），并运行 `just gen-api` 同步前端 SDK。验证：`cd backend && uv run pyright && uv run pytest tests/test_layer_doc.py tests/test_tool_registry.py -q`。
- [x] 1.2 在 `backend/app/providers/base.py`、`cloud_provider.py`、`dashscope_adapter.py`、`adapters.py` 与 `api/providers.py` 增加 `reference_images` 透传、`supports_multi_reference` 能力声明与 `provider.multi_reference_unsupported` 显式拒绝逻辑。验证：`cd backend && uv run pytest tests/test_provider_registry.py tests/test_dashscope_adapter.py -q`。
- [x] 1.3 在 `backend/app/worker/worker.py` 解析 `reference_layer_ids`（含隐藏参考图层）并传入 Provider，在 `backend/app/agent/context_window.py` 与 `planner.py` 支持 `@图层名` 与跨图层参考指代绑定。验证：`cd backend && uv run pytest tests/test_worker_tools.py tests/test_agent_context_window.py -q`。

## 2. 分层 PSD 双向导入与导出

- [x] 2.1 在 `backend/pyproject.toml` 引入 `psd-tools` 与 `pytoshop`（或兼容 PSD 读写库），新增 `backend/app/services/psd_svc.py` 实现 `LayerDocument` 导出为分层 `.psd` 与 `.psd` 解析为图层树（含栅格与文字图层）。验证：`cd backend && uv run pytest tests/test_psd_interop.py -q`。
- [x] 2.2 在 `backend/app/api/export.py` 扩展 `ExportFormat` 支持 `"psd"`，在 `backend/app/api/sessions.py` 新增 `POST /api/sessions/import-psd`（≤50MB、≤50 图层校验），运行 `just gen-api` 更新 SDK。验证：`cd backend && uv run pytest tests/test_export_fidelity.py tests/test_sessions.py -q`。

## 3. 前端参考图交互与 PSD 入口

- [x] 3.1 在 `frontend/src/features/ai-tools/AiToolsPanel.tsx` 与 `frontend/src/features/agent-bar/AgentBar.tsx` 增加参考图层选择器与 `@图层名` 自动补全。验证：`cd frontend && pnpm typecheck && pnpm test src/features/ai-tools/__tests__/AiToolsPanel.test.tsx src/features/agent-bar/__tests__/AgentBar.test.tsx`。
- [x] 3.2 在 `frontend/src/features/export/ExportModal.tsx` 增加 `PSD` 导出选项，在 `frontend/src/pages/workspace/UploadDropzone.tsx` 支持 `.psd` 拖拽导入建会话。验证：`cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test src/features/export/__tests__/ExportModal.test.tsx`。

## 4. 端到端与全量回归验收

- [x] 4.1 补充多图参考生成、PSD 导出与导入往返的 E2E 测试并运行全量校验。验证：`just verify` 与 `cd frontend && pnpm exec playwright test e2e/studio.spec.ts`。
