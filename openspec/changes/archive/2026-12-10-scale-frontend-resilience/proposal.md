## Why

高并发与长会话场景下，前端源码审计暴露出六类严重的稳定性、流量放大与浏览器资源泄漏隐患，直接威胁服务端 SSE/API 承载能力与客户端长时间编辑体验：

1. **SSE 重连风暴与连接泄漏** (`frontend/src/features/agent-bar/useSSE.ts:127-145, 220-243`, `frontend/src/pages/editor/hooks/useEditorAgentSession.ts:228-243`, `frontend/src/pages/batch/BatchStudioPage.tsx:171-209`)：
   - `useSSE` 将 7 个回调函数直接放入 `useEffect` 依赖数组，任意回调引用变更都会触发 `EventSource` 销毁重建；浏览器原生 `EventSource` 在 `onerror` 后按固定短间隔无限重试，引发大规模重连风暴。
   - 每次 `onopen` 无条件触发 5 路全量 `invalidateQueries`（`session`、`revisions`、`revision-tree`、`agent-messages`、`plans`）；页面切至后台后仍长期占满服务端 SSE 长连接槽位。
2. **Batch SSE 480x 读请求放大** (`frontend/src/pages/batch/BatchStudioPage.tsx:175-200`)：
   - 收到任意批处理 SSE 事件（`snapshot`/`batch_started`/`item_progress`/`item_completed`/`item_failed`/`batch_completed`/`batch_cancelled`）均丢弃 `evt.data`，无节流全量请求 `GET /api/batch-jobs/{batch_id}`，20 图 × 5 步任务产生高达 480 倍读请求放大。
3. **QueryClient 零缓存与编辑器级联失效** (`frontend/src/App.tsx:16`, `frontend/src/pages/editor/hooks/useEditorAgentSession.ts:149-232`)：
   - 全局 `new QueryClient()` 未配置 `staleTime`/`refetchOnWindowFocus`/`retry`；`onAgentMessage` 在 `setQueryData` 后仍冗余触发 `invalidateQueries`；`invalidateSessionQueries` 无防抖合并；收到自身刚提交的 `revision_updated` 事件时仍触发全量刷新。
4. **WebGL2 显存泄漏与 Context Restored 黑屏** (`frontend/src/features/canvas/WebGLColorPipeline.ts:134, 159-161, 184-232`, `frontend/src/features/canvas/RasterLayerNode.tsx:66-70`)：
   - `textures` 使用 `WeakMap` 缓存，图像被 GC 后对应 GPU `WebGLTexture` 永不调用 `gl.deleteTexture()`；`linkProgram` 后未 `deleteShader()`，`destroy()` 漏释放 `vao`/`vbo`；`webglcontextrestored` 未通知 `RasterLayerNode` 重绘；图层卸载时未清零 2D 输出 Canvas 尺寸释放 backing store。
5. **ONNX Runtime (SAM) Hover Tensor 显存泄漏** (`frontend/src/features/canvas/samOnnxPreview.ts:228-390`, `frontend/src/features/canvas/useSamHoverPreview.ts:65-75`)：
   - `decodeHoverPoint` 每次悬停（约 16Hz）新建 5 个输入 `ort.Tensor` 与输出 Tensor 却从未 `dispose()`，且每次 `renderMaskLogitsToCanvas` 新建离屏 Canvas；`dispose()` 未释放 `embeddingTensor`；`segmentEmbedding` 网络请求不可中断。
6. **文档历史、点选取消与批量上传/导出稳健性不足** (`frontend/src/features/canvas/useDocumentHistory.ts:306-446`, `frontend/src/pages/editor/hooks/useEditorDocumentActions.ts:191-196`, `frontend/src/pages/editor/hooks/useEditorSelection.ts:192-211`, `frontend/src/pages/batch/BatchStudioPage.tsx:212-263, 372-386`, `frontend/src/features/canvas/layerCompositing.ts:138`, `frontend/src/features/canvas/BlurHashCanvas.ts:3`, `frontend/src/features/canvas/CanvasStage.tsx:270-280, 467`, `frontend/src/pages/editor/StudioEditorPage.tsx:348-354`)：
   - render 期高频全量 `JSON.stringify` 计算 `isDirty`；自动保存 PATCH 与 SAM 点选无 `AbortController`；透明度与旋转操作未走 `preview` + `commitPreview` 导致历史栈和保存请求抖动。
   - 批量上传串行无大小/MIME 校验且卸载竞态下泄漏 `ObjectURL`，缺少 Presigned URL 两阶段上传扩展点；ZIP 导出后立即 `revokeObjectURL` 在慢速浏览器下载中可能截断。
   - `applyMaskedCompositeCached` 每次重建 Canvas；`BlurHashCanvas` 无限增长 `Map`；吸管 `stage.toCanvas()` 整屏光栅化；`prefetchRevision` 重复解码图像；画笔光标高频 React state 重渲染。

## What Changes

- **SSE 连接生命周期与退避重连改造** (`useSSE.ts`, `useEditorAgentSession.ts`, `BatchStudioPage.tsx`)：
  - 将所有回调收口至 `callbacksRef`，`useEffect` 依赖严格收窄为 `[sessionId, baseUrl]`。
  - 在 `onerror` 主动调用 `es.close()` 接管重连，实施 **Truncated Exponential Backoff + Full Jitter**（`delay = Math.random() * Math.min(30_000, 1000 * 2 ** attempt)`，`maxRetries = 10` 后进入“点击重试”降级态并暴露 `connectionState` / `retryConnection`）。
  - 监听 `document.visibilitychange`：标签页隐藏超过 `30_000ms` 主动断开释放服务端连接；恢复可见时按需重连并携带 `Last-Event-ID`（经由 query param 透传以兼容原生 `EventSource`），避免无条件 `onopen` 5 连发全量 `invalidateQueries`。
- **Batch SSE 增量状态合并与并发上传/稳健导出** (`BatchStudioPage.tsx`)：
  - 直接解析 SSE `evt.data` 增量更新 `activeBatch`（`item_id`/`progress`/`status`/`completed_items`/`failed_items`），仅在首次进入或终态时全量拉取；兜底刷新增加 `500ms` 节流与 `AbortController`。
  - 批量上传升级为并发池（并发度 `3`）+ 单文件 `20MB` 大小与允许 MIME 类型前端校验 + `isMountedRef`/`AbortController` 防 `ObjectURL` 泄漏，并预留 Presigned URL 两阶段上传策略接口（`UploadStrategy`）。
  - ZIP 导出下载后将 `URL.revokeObjectURL` 延迟 `60_000ms` 执行（卸载时安全清理定时器或延迟释放）。
- **QueryClient 与编辑器级联失效收敛** (`App.tsx`, `agentSseEvents.ts`, `useEditorAgentSession.ts`, `useDocumentHistory.ts`)：
  - 全局 `QueryClient` 配置 `defaultOptions.queries = { staleTime: 30_000, refetchOnWindowFocus: false, retry: 1 }`。
  - `invalidateSessionQueries` 增加按 `sessionId` 去重的 `200ms` 合并防抖；移除 `onAgentMessage` `setQueryData` 后多余的 `invalidateQueries`；收到 `revision_updated` 时若 `event.revision_id === lastSavedRevisionId` 则跳过全量刷新。
- **WebGL2 显存预算 LRU 与 Context Restored 恢复** (`WebGLColorPipeline.ts`, `RasterLayerNode.tsx`)：
  - 用显存预算 LRU `Map`（默认上限 `256MB` 或 `16` 张纹理，先到先淘汰）替换 `WeakMap`，淘汰及 `evictTexture(source)` 时显式调用 `gl.deleteTexture()`。
  - `linkProgram` 完成后立即 `gl.deleteShader()`；`destroy()` 完整清理所有缓存纹理、`vao`、`vbo`、`program`。
  - 新增 `onRestored(listener)` 订阅器在 `webglcontextrestored` 后通知 `RasterLayerNode` 递增修订版本触发重绘；`RasterLayerNode` 卸载时清空 `layerCanvasRef.current.width = 0; height = 0` 并调用 `pipeline.evictTexture()`。
- **ONNX Runtime (SAM) Hover 显存防泄漏与可取消请求** (`samOnnxPreview.ts`, `useSamHoverPreview.ts`)：
  - 在 `SamOnnxDecoderClient` 实例中复用常量 Tensor（`maskInput`、`hasMaskInput`、`origImSize`）；`decodeHoverPoint` 在 `try...finally` 中将输出 logits 拷贝为独立 `Float32Array` 后显式 `dispose()` 所有本次输入与输出 Tensor；`dispose()` 释放 `embeddingTensor`、常量 Tensor 与推理会话。
  - `renderMaskLogitsToCanvas` 支持复用离屏绘制 Canvas（传入可复用目标 Canvas）；`useSamHoverPreview` 的 `segmentEmbedding` 请求接入 `AbortController`。
- **文档历史、点选取消与画布高频交互性能优化** (`useDocumentHistory.ts`, `useEditorDocumentActions.ts`, `useEditorSelection.ts`, `layerCompositing.ts`, `BlurHashCanvas.ts`, `CanvasStage.tsx`, `StudioEditorPage.tsx`)：
  - `useDocumentHistory` 用单调递增整数 `docVersion` 与 `lastPersistedVersion` 比对替代 render 期全量 `JSON.stringify`；自动保存 PATCH 接入 `AbortController`（切换分支/卸载时中止）。
  - `useEditorDocumentActions` 中图层透明度/旋转连续交互改走 `preview` + `commitPreview`；`useEditorSelection` 的 SAM 点选请求接入 `AbortController`（新点选或卸载时中止旧请求）。
  - `applyMaskedCompositeCached` 原地复用已分配 Canvas；`BlurHashCanvas` 改为容量 `100` 的 LRU 缓存并在淘汰时清零 Canvas；`CanvasStage` 吸管改为 `1x1` 局部区域采样，画笔光标位置改用 `ref` + `transform: translate3d(...)` 零 React 重渲染；`StudioEditorPage` 的 `prefetchRevision` 用 `Set<string>` 去重。

## Capabilities

### New Capabilities
- *(None — all resilience and resource-lifecycle improvements strengthen existing capabilities.)*

### Modified Capabilities
- `client-revision-sync`: 收敛 SSE 连接生命周期与指数退避重连、后台可见性断连、`Last-Event-ID` 恢复、全局 `QueryClient` 缓存与防抖失效合并、同源 revision 去重、`docVersion` 脏检查与自动保存可取消性。
- `batch-processing-pipeline`: Batch Studio SSE 增量解析与 500ms 节流兜底、并发池（3 并发）与 20MB/MIME 前端校验、ObjectURL 卸载防泄漏、Presigned URL 两阶段上传扩展契约、ZIP 导出 60s 延迟回收 ObjectURL。
- `canvas-and-webgl`: WebGL2 纹理 LRU 显存预算与显式释放、`webglcontextrestored` 重绘订阅器、图层卸载 Canvas 回收、遮罩合成原地复用、BlurHash 100 条 LRU、吸管 1x1 局部采样、画笔光标 `translate3d` 零重渲染、透明度/旋转 `preview`+`commitPreview`、Revision 预取 `Set` 去重。
- `browser-sam2-onnx-preview`: ONNX 常量 Tensor 复用、`decodeHoverPoint` `try...finally` 显式 `dispose()` 与 logits 拷贝、`embeddingTensor` 释放、离屏绘制 Canvas 复用、embedding 请求与点选 `AbortController` 取消机制。

## Impact

- **Wave 与 Worktree 文件边界**：
  - **所属波次**：**Wave 1**（与后端 3 个 worktree 100% 并行开发，无任何跨端阻塞依赖）。
  - **独占文件域**：严格限定在 `frontend/src/**`，**严禁触碰 `backend/`、`nginx.conf` 或任何后端 OpenAPI 契约文件**。
- **核心涉及文件**（均位于 `frontend/src/**`）：
  - SSE 与状态同步：`features/agent-bar/useSSE.ts`, `pages/editor/hooks/useEditorAgentSession.ts`, `pages/editor/helpers/agentSseEvents.ts`, `App.tsx`
  - 批处理流水线：`pages/batch/BatchStudioPage.tsx`（及配套上传策略/SSE 增量合并 helper）
  - WebGL2 与画布渲染：`features/canvas/WebGLColorPipeline.ts`, `features/canvas/RasterLayerNode.tsx`, `features/canvas/layerCompositing.ts`, `features/canvas/BlurHashCanvas.ts`, `features/canvas/CanvasStage.tsx`, `pages/editor/StudioEditorPage.tsx`
  - SAM ONNX 预览与点选：`features/canvas/samOnnxPreview.ts`, `features/canvas/useSamHoverPreview.ts`, `pages/editor/hooks/useEditorSelection.ts`
  - 文档历史与动作：`features/canvas/useDocumentHistory.ts`, `pages/editor/hooks/useEditorDocumentActions.ts`
  - 国际化与测试：`i18n/locales/{en,zh-CN}.json` 及对应 `__tests__/*.test.{ts,tsx}`
- **依赖与兼容**：零新增 npm 依赖；对现有后端 API 与 `LayerDocument` / `ToolSpec` 契约 100% 向后兼容；Presigned URL 两阶段上传仅在前端定义可选策略接口与默认直传实现，待后端支持后零破坏切换。
