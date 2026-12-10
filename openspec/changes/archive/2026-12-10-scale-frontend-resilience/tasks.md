## 1. SSE 连接稳定性、退避重连与可见性管理

- [x] 1.1 在 `frontend/src/features/agent-bar/useSSE.ts` 中将全部回调（`onStepCompleted`、`onPlanUpdated`、`onAgentMessage`、`onAgentStep`、`onRevisionUpdated`、`onOpen`、`onError`）收口到 `callbacksRef`，将主 `useEffect` 依赖严格收窄为 `[sessionId, baseUrl]`。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/agent-bar/__tests__/useSSE.test.tsx`
- [x] 1.2 在 `frontend/src/features/agent-bar/useSSE.ts` 的 `onerror` 中主动调用 `es.close()` 接管重连，实施 Truncated Exponential Backoff + Full Jitter（`delay = Math.random() * Math.min(30_000, 1000 * 2 ** attempt)`），`maxRetries = 10` 后切入 `"degraded"` 态并暴露 `connectionState` 与 `retryConnection()`（并在 UI 中提供“点击重试”入口与 `en.json`/`zh-CN.json` 文案）。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/agent-bar/__tests__/useSSE.test.tsx`
- [x] 1.3 在 `frontend/src/features/agent-bar/useSSE.ts` 中监听 `document.visibilitychange`（隐藏超过 `30_000ms` 主动断开释放服务端连接，恢复可见时携带 `last_event_id` 重连），并在 `useEditorAgentSession.ts` 中取消首次 `onopen` 无条件 5 连发 `invalidateQueries`。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/agent-bar/__tests__/useSSE.test.tsx src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts`

## 2. Batch SSE 增量合并、并发上传与稳健导出

- [x] 2.1 在 `frontend/src/pages/batch/BatchStudioPage.tsx`（及抽离的纯函数 helper）中直接解析 SSE `evt.data` 增量更新 `activeBatch`（`item_id`/`progress`/`status`/`completed_items`/`failed_items`），仅在首次进入或终态时全量拉取，并为兜底刷新增加 `500ms` 节流与 `AbortController`。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/pages/batch/__tests__/BatchStudioPage.test.tsx`
- [x] 2.2 在 `frontend/src/pages/batch/BatchStudioPage.tsx` 中将批量上传改造为最大并发 3 的并发池 + 单文件 `20MB` / MIME（`image/png`, `image/jpeg`, `image/webp`）前端校验 + `isMountedRef`/`AbortController` 防 `ObjectURL` 泄漏，并定义 `AssetUploadStrategy` 预留 Presigned URL 两阶段上传接口。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/pages/batch/__tests__/BatchStudioPage.test.tsx src/features/batch/__tests__/BatchUploadSection.test.tsx`
- [x] 2.3 在 `frontend/src/pages/batch/BatchStudioPage.tsx` 的 `handleExportZip` 中将 `URL.revokeObjectURL(url)` 延迟 `60_000ms` 执行，并在单测中用 fake timers 验证延迟回收行为。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/pages/batch/__tests__/BatchStudioPage.test.tsx`

## 3. QueryClient 缓存策略与编辑器级联失效收敛

- [x] 3.1 在 `frontend/src/App.tsx` 中为全局 `QueryClient` 配置 `defaultOptions.queries = { staleTime: 30_000, refetchOnWindowFocus: false, retry: 1 }`。验证命令：`cd frontend && pnpm typecheck && pnpm exec vitest run --environment jsdom src/pages/editor/__tests__/StudioEditorPage.test.tsx`
- [x] 3.2 在 `frontend/src/pages/editor/helpers/agentSseEvents.ts` 中为 `invalidateSessionQueries` 实现按 `sessionId` 去重的 `200ms` 合并防抖（含清理导出函数）。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts`
- [x] 3.3 在 `frontend/src/pages/editor/hooks/useEditorAgentSession.ts` 中移除 `onAgentMessage` `setQueryData` 后多余的 `invalidateQueries(["agent-messages", sessionId])`，并在 `onRevisionUpdated` 中比对本地 `lastSavedRevisionId`，匹配时跳过全量刷新。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts`

## 4. WebGL2 显存预算 LRU 与 Context Restored 恢复

- [x] 4.1 在 `frontend/src/features/canvas/WebGLColorPipeline.ts` 中将 `WeakMap` 纹理缓存替换为显存预算 LRU `Map`（上限 `256MB` 或 `16` 张纹理），淘汰与 `evictTexture(source)` 时显式调用 `gl.deleteTexture()`；在 `linkProgram` 后调用 `gl.deleteShader()`，在 `destroy()` 中完整清理 `textures`/`vao`/`vbo`/`program`。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/webgl-pipeline.test.ts`
- [x] 4.2 在 `frontend/src/features/canvas/WebGLColorPipeline.ts` 中新增 `onRestored(listener)` 订阅器并在 `webglcontextrestored` 重建完成后触发；在 `frontend/src/features/canvas/RasterLayerNode.tsx` 中订阅 `onRestored` 触发重绘，并在卸载时执行 `layerCanvasRef.current.width = 0; layerCanvasRef.current.height = 0` 与 `pipeline.evictTexture()`。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/webgl-pipeline.test.ts src/features/canvas/__tests__/CanvasStage.test.tsx`

## 5. ONNX Runtime (SAM) Hover Tensor 显存防泄漏与可中断请求

- [x] 5.1 在 `frontend/src/features/canvas/samOnnxPreview.ts` 中预分配复用常量 Tensor（`maskInput`/`hasMaskInput`/`origImSize`/`pointLabels`）；在 `decodeHoverPoint` 中使用 `try...finally` 拷贝输出 logits 为独立 `Float32Array` 后显式 `dispose()` 本次输入与全部输出 Tensor；在 `dispose()` 中释放 `embeddingTensor` 与常量 Tensor；为 `renderMaskLogitsToCanvas` 增加可选 `reuseCanvas` 参数原地复用离屏 Canvas。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/samOnnxPreview.test.ts`
- [x] 5.2 在 `frontend/src/features/canvas/useSamHoverPreview.ts` 中复用离屏 `previewCanvasRef` 并在 `segmentEmbedding` 请求中接入 `AbortController`（卸载或切换图层时中止）。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/samOnnxPreview.test.ts src/pages/editor/hooks/__tests__/useEditorSelection.test.ts`

## 6. 文档历史、点选取消与画布高频路径优化

- [x] 6.1 在 `frontend/src/features/canvas/useDocumentHistory.ts` 中引入单调递增整数 `docVersion` 与 `lastPersistedVersion` 替代 render 期全量 `JSON.stringify` 计算 `isDirty`，并为自动保存 `PATCH` 接入 `AbortController`（切换分支或卸载时中止）。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/useDocumentHistory.test.tsx`
- [x] 6.2 在 `frontend/src/pages/editor/hooks/useEditorDocumentActions.ts` 与 `useDocumentHistory.ts` 中将图层透明度与旋转的连续调整改走 `preview` + `commitPreview`；在 `frontend/src/pages/editor/hooks/useEditorSelection.ts` 中为 SAM 点选 `segmentPoint` 请求接入 `AbortController` 并静默忽略 `AbortError`。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/pages/editor/hooks/__tests__/useEditorDocumentActions.test.ts src/pages/editor/hooks/__tests__/useEditorSelection.test.ts`
- [x] 6.3 在 `frontend/src/features/canvas/layerCompositing.ts` 中令 `applyMaskedCompositeCached` 原地复用已分配 Canvas；在 `frontend/src/features/canvas/BlurHashCanvas.ts` 中将缓存改为容量 `100` 的 LRU 并在淘汰时清零 Canvas 尺寸。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/layerCompositing.test.ts`
- [x] 6.4 在 `frontend/src/features/canvas/CanvasStage.tsx` 中将吸管 `handleSampleColor` 改为 `1×1` 局部区域采样、将画笔光标位置改为 DOM `ref` + `translate3d` 零 React 重渲染；在 `frontend/src/pages/editor/StudioEditorPage.tsx` 中为 `prefetchRevision` 增加 `Set<string>` 去重。验证命令：`cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/CanvasStage.test.tsx src/pages/editor/__tests__/StudioEditorPage.test.tsx`

## 7. 全量质量门禁与 Worktree 边界验收

- [x] 7.1 运行前端代码规范、类型检查、全量单元测试与产物预算校验，并确认 `git diff --name-only` 严格仅包含 `frontend/src/**`（未触碰 `backend/` 或 `nginx.conf`）。验证命令：`cd frontend && npx @biomejs/biome check --write src && pnpm typecheck && pnpm exec vitest run --environment jsdom && pnpm build && pnpm check:bundle`
