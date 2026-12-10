## Context

`AgentPictureFixer` 前端基于 React 19 + TypeScript + Vite + Konva (`react-konva`) + Offscreen WebGL2 + TanStack Query v5 + `onnxruntime-web` 构建。在系统面向规模化并发与长会话压测的架构升级中，前端承担着降低后端无效读流量/长连接占用，以及防止浏览器 GPU 显存与 WASM 堆内存泄漏的关键职责。

本变更归属 **Wave 1**，Wave 1 共包含 4 个 100% 并行推进的 worktree（`scale-frontend-resilience`、`scale-agent-vlm-async`、`scale-worker-provider-resilience`、`scale-db-storage-media`；`scale-api-sse-gateway` 归属 **Wave 2**），所有代码改动严格收敛在 `frontend/src/**` 内。

## Goals / Non-Goals

### Goals
- **消除 SSE 重连风暴与无效连接占用**：实现稳定 `useSSE` 生命周期、Truncated Exponential Backoff + Full Jitter 受控重连、`maxRetries = 10` 手动重试降级、后台隐藏 `30s` 自动断连与 `Last-Event-ID` 恢复。
- **消除 Batch SSE 480x 读请求放大**：直接消费 SSE `evt.data` 做增量状态合并，兜底全量拉取受 `500ms` 节流与 `AbortController` 保护。
- **收敛 TanStack Query 级联失效**：全局 `QueryClient` 启用合理缓存与窗口聚焦不重拉；按 `sessionId` 对 `invalidateSessionQueries` 做 `200ms` 防抖合并；消除冗余与自触发刷新。
- **封堵 WebGL2 与 ONNX (SAM) 显存/内存泄漏**：WebGL2 纹理改用有界显存预算 LRU 并显式 `gl.deleteTexture()`；完整处理 `webglcontextrestored` 与卸载回收；ONNX Hover 推理复用常量 Tensor 并在 `try...finally` 中显式 `dispose()` 所有临时 Tensor。
- **消除高频交互主线程卡顿与竞态**：用 `docVersion` 整数替代 render 期 `JSON.stringify`；自动保存 PATCH、SAM embedding 与点选请求全部接入 `AbortController`；透明度/旋转走 `preview` + `commitPreview`；批处理上传改并发池（3 并发）+ 前端 20MB/MIME 校验 + ObjectURL 安全回收 + Presigned URL 两阶段扩展点；吸管 1x1 局部采样、画笔光标 `translate3d`、遮罩合成 Canvas 原地复用、BlurHash 100 条 LRU、Revision 预取 `Set` 去重。

### Non-Goals
- 不修改任何 `backend/**`、`nginx.conf` 或自动生成的 `frontend/src/api/generated/**` 文件。
- 不引入第三方状态管理/网络库或新增 npm 依赖。
- 不在本变更中启用实际的后端 Presigned URL 签发逻辑（仅在前端预留契约接口与默认直传适配器）。
- 不改变既有 `LayerDocument` JSONB 结构或视觉设计稿。

## Decisions

### 1. `useSSE` 受控重连、回调稳定化与页面可见性管理
- **回调收口**：引入 `callbacksRef = useRef({ onStepCompleted, onPlanUpdated, onAgentMessage, onAgentStep, onRevisionUpdated, onOpen, onError })`，每次 render 同步写入最新引用。主 `useEffect` 依赖数组严格收窄为 `[sessionId, baseUrl]`，彻底杜绝因父组件回调重建导致的连接撕裂。
- **连接状态机**：新增对外状态 `connectionState: "idle" | "connecting" | "connected" | "reconnecting" | "degraded"` 与手动重连方法 `retryConnection: () => void`。
- **指数退避 + Full Jitter**：
  - 在 `EventSource` 原生连接错误（非 `MessageEvent`）回调中**立即调用 `es.close()`**，禁止浏览器原生无退避自动重连，由 hook 定时器接管。
  - 重试计数 `attempt` 从 `0` 递增至 `MAX_RETRIES = 10`；第 `attempt` 次重连延迟公式：
    $$\text{delay}(\text{attempt}) = \text{Math.random()} \times \min(30\_000,\; 1000 \times 2^{\text{attempt}})$$
  - 当 `attempt >= 10` 时停止自动调度，切换至 `connectionState = "degraded"`，界面提示“连接已断开，点击重试”，调用 `retryConnection()` 重置 `attempt = 0` 并立即建连。
  - 每次成功 `onopen` 重置 `attempt = 0` 并置 `connectionState = "connected"`。
- **`Last-Event-ID` 追踪与 `onopen` 刷新收敛**：
  - 记录最近收到的 `evt.lastEventId` 至 `lastEventIdRef.current`。重连构建 URL 时，若存在 `lastEventIdRef.current`，附加 `?last_event_id=<encoded>`（兼容原生 `EventSource` 无法自定义请求头的限制，同时与后端 `scale-api-sse-gateway` 断点续传无缝对接）。
  - 区分**首次建连**与**断线重连**：首次建连时 `useQuery` 已经拉取初始数据，不再无条件触发 5 路 `invalidateQueries`；仅在断线重连（`wasDisconnectedRef.current === true`）且未携带有效 `lastEventId` 续传时，通过 `onOpen({ isReconnect: true, hasLastEventId })` 按需触发单次合并后的状态校准。
- **后台标签页自动断连 (`visibilitychange`)**：
  - 监听 `document.visibilitychange`。当 `document.visibilityState === "hidden"` 时启动 `30_000ms` 定时器；若 30s 内未恢复可见，主动调用 `es.close()` 释放服务端 SSE 连接并标记 `pausedByVisibilityRef.current = true`（不计入失败重试）。
  - 当恢复为 `"visible"` 时取消待执行断连定时器；若此前因隐藏而断开，立即以 `lastEventIdRef.current` 恢复连接。

### 2. Batch Studio SSE 增量更新与 500ms 节流兜底
- **SSE 增量解析**：在 `BatchStudioPage.tsx`（及抽离的纯函数 `applyBatchSseEvent(prev, eventName, rawData)`）中直接 `JSON.parse(evt.data)`：
  - `snapshot`：若包含完整 `BatchJobDetailResponse` 字段则直接合并更新，否则触发兜底刷新。
  - `batch_started`：更新 `status: "running"`。
  - `item_progress` / `item_completed` / `item_failed`：按 `item_id` 定位 `prev.items` 中对应条目，增量更新 `status`、`progress`、`output_asset_id`、`error_message`，并同步更新顶层 `completed_items`、`failed_items`、`status`（若载荷提供则直接采信，否则按条目增量重算）。
  - `batch_completed` / `batch_cancelled`：更新批处理终态、关闭 `EventSource`、执行**一次**全量 `getBatchJobApiBatchJobsBatchIdGet` 校验最终状态并 `invalidateQueries({ queryKey: ["batch-jobs"] })`。
- **500ms 节流兜底 + `AbortController`**：
  - 仅在首次进入页面、JSON 解析异常、事件缺少关键字段或到达终态时才触发 HTTP 全量拉取。
  - 非终态兜底刷新函数受 `500ms` 节流保护（`trailing` 合并），且每次拉取通过 `AbortController` 取消尚未完成的旧请求与卸载时的残留请求。

### 3. `QueryClient` 全局默认策略与编辑器级联失效收敛
- **`App.tsx` 全局配置**：
  ```ts
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        retry: 1,
      },
    },
  });
  ```
- **200ms 按 `sessionId` 合并防抖** (`agentSseEvents.ts`)：
  - 维护 `pendingInvalidations = new Map<string, ReturnType<typeof setTimeout>>()`。
  - 调用 `invalidateSessionQueries(queryCache, sid)` 时，若 `sid` 已有挂起定时器则直接合并（或重置至 `200ms` 窗口末统一执行），窗口到期后仅触发一次 `["session", sid]`、`["revisions", sid]`、`["revision-tree", sid]` 失效；同时导出 `cancelPendingSessionInvalidation(sid)` 供会话卸载/测试清理。
- **消除冗余与自触发刷新** (`useEditorAgentSession.ts`)：
  - `onAgentMessage` 已通过 `queryCache.setQueryData(["agent-messages", sessionId], ...)` 原地写入消息，移除紧随其后的冗余 `invalidateQueries({ queryKey: ["agent-messages", sessionId] })`（仅在消息关联 plan 变化时按需失效 `plans`）。
  - `useEditorAgentSession` 接收 `getLastSavedRevisionId?: () => string | null`（来自 `useDocumentHistory` 的 `lastSavedRevisionIdRef`）。当 `onRevisionUpdated(event)` 收到 `event.revision_id === getLastSavedRevisionId?.()` 时，直接跳过全量 `invalidateSession(sessionId)`。

### 4. WebGL2 显存预算 LRU、资源清理与 Context Restored 恢复
- **有界显存预算 LRU 纹理缓存** (`WebGLColorPipeline.ts`)：
  ```ts
  interface CachedTextureEntry {
    texture: WebGLTexture;
    byteSize: number; // width * height * 4 (RGBA8)
  }
  ```
  - 将 `private textures = new WeakMap<...>()` 替换为 `private textures = new Map<TexImageSource, CachedTextureEntry>()`，配套 `private totalTextureBytes = 0`，默认预算 `maxTextureBytes = 256 * 1024 * 1024`（256MB）且 `maxTextureCount = 16`。
  - 命中缓存时执行 `delete` + `set` 刷新 LRU 顺序。
  - 插入新纹理前循环淘汰最久未使用条目（`this.textures.keys().next().value`），直到 `totalTextureBytes + newBytes <= maxTextureBytes` 且 `textures.size < maxTextureCount`（单张超预算纹理允许保留 1 张以避免渲染失败）；每次淘汰均显式调用 `gl.deleteTexture(entry.texture)` 并扣减 `totalTextureBytes`。
  - 暴露 `evictTexture(source: TexImageSource): void` 供外部（如 `RasterLayerNode` 卸载或换图时）主动释放单张纹理。
- **Shader / VAO / VBO / Program 完整生命周期**：
  - `initGL()` 中将 `vbo` 保存为成员变量 `private vbo: WebGLBuffer | null = null`；在 `gl.linkProgram(program)` 之后无论成功与否均在 `finally` 中调用 `gl.deleteShader(vertShader)` 与 `gl.deleteShader(fragShader)`。
  - `destroy()` 遍历 `this.textures` 逐一 `gl.deleteTexture()` 并清空计数，依次调用 `gl.deleteVertexArray(this.vao)`、`gl.deleteBuffer(this.vbo)`、`gl.deleteProgram(this.program)`，并移除 `webglcontextlost`/`webglcontextrestored` 事件监听器。
- **Context Restored 订阅器与图层卸载回收**：
  - `WebGLColorPipeline` 维护 `private restoredListeners = new Set<() => void>()`，提供 `onRestored(listener: () => void): () => void` 返回取消订阅函数。
  - `webglcontextlost` 时清空 `this.textures.clear(); this.totalTextureBytes = 0;`（上下文丢失后旧句柄已失效）；`webglcontextrestored` 中 `this.initGL()` 成功后遍历触发全部 `restoredListeners`。
  - `RasterLayerNode.tsx` 订阅 `pipeline.onRestored(() => setContextEpoch((e) => e + 1))` 并将其纳入渲染 `useMemo` 依赖，确保恢复后自动重绘；组件卸载 `useEffect` cleanup 中将 `layerCanvasRef.current.width = 0; layerCanvasRef.current.height = 0`，并对当前 `imageElement` 调用 `pipeline.evictTexture(imageElement)`。

### 5. ONNX Runtime (SAM) Hover 显存防泄漏与可中断初始化
- **常量 Tensor 复用与 `try...finally` 显式释放** (`samOnnxPreview.ts`)：
  - 在 `SamOnnxDecoderClient` 构造函数中预分配并复用跨帧常量 Tensor：`maskInputTensor` (`[1, 1, 256, 256]` 全零)、`hasMaskInputTensor` (`[1]` 值 `0`)、`origImSizeTensor` (`[2]` 值 `[input_height, input_width]`)、`pointLabelsTensor` (`[1, 2]` 值 `[1, -1]`)。
  - `decodeHoverPoint(layerX, layerY)` 仅创建当次 `pointCoords` Tensor，在 `try...finally` 中执行 `session.run(...)`：
    - 拷贝输出 logits：`new Float32Array(maskOutput.data)`（脱离 ORT 内部 WASM/WebGPU 缓冲区生命周期）。
    - 在 `finally` 中调用 `pointCoords.dispose?.()` 以及遍历 `Object.values(outputs)` 调用每个输出 Tensor 的 `dispose?.()`。
  - `dispose()` 依次调用 `embeddingTensor.dispose?.()`、所有常量 Tensor 的 `dispose?.()`，最后调用 `session.release?.()`，并设置 `disposed = true` 防止释放后继续推理。
- **离屏绘制 Canvas 复用**：
  - `renderMaskLogitsToCanvas(logits, maskWidth, maskHeight, threshold = 0.0, crop?, reuseCanvas?: HTMLCanvasElement | null)`：若传入 `reuseCanvas`，原地调整其宽高并 `clearRect` / `putImageData` 复用，避免每 60ms 悬停新建一个 DOM Canvas 与 ImageData backing store。
  - `useSamHoverPreview` 维护 `previewCanvasRef = useRef<HTMLCanvasElement | null>(null)`，卸载时清零宽高。
- **`segmentEmbedding` 请求可中断** (`useSamHoverPreview.ts`)：
  - 在 `useEffect` 内创建 `const controller = new AbortController()`，传入 `segmentEmbeddingApiSessionsSessionIdSegmentEmbeddingPost({ path, body, signal: controller.signal })`，cleanup 时调用 `controller.abort()`，并忽略 `AbortError`。

### 6. 文档历史、点选取消与批量上传/导出/画布微优化
- **`docVersion` 整数脏检查与自动保存可取消** (`useDocumentHistory.ts`)：
  - 在 history reducer 状态中维护单调递增整数 `docVersion`（每次 `commit`/`undo`/`redo`/`reset` 递增）与 `lastPersistedVersionRef`（成功保存或 `reset` 同步服务端文档时更新为对应版本号）。
  - `isDirty` 改为 `currentVersion !== lastPersistedVersion`（或存在未提交 preview），彻底移除 render 期全量 `JSON.stringify(currentDocument)`；`persistCommittedDocument` 与 `useEffect` 也用版本号判断是否需要保存，并将 `AbortController` 传入 `updateSessionApiSessionsSessionIdPatch({ ..., signal })`，在 `branchEpochRef` 变更或组件卸载时中止在途 PATCH。
- **透明度/旋转走 `preview` + `commitPreview`** (`useEditorDocumentActions.ts`, `useDocumentHistory.ts`)：
  - 为 `useDocumentHistory` 补充 `previewLayerOpacity(layerId, opacity)` 与 `previewLayerTransform(layerId, transform)`（或复用于连续拖拽的 `previewLayerPatch`），拖动透明度滑块或旋转控制柄期间仅更新 `previewDocument`，释放时调用 `commitPreview()` 生成单条历史记录并触发一次持久化。
- **SAM 点选请求取消** (`useEditorSelection.ts`)：
  - 维护 `segmentPointAbortRef = useRef<AbortController | null>(null)`；每次 `handleSelectionPointClick` 先 `abort()` 上一次未完成请求再发起新请求（传 `signal`），组件卸载或切换 session 时 `abort()`，且捕获 `AbortError` 静默忽略不弹错误提示。
- **批量上传并发池、前置校验、防泄漏与 Presigned URL 扩展契约** (`BatchStudioPage.tsx`)：
  - 定义常量 `MAX_UPLOAD_CONCURRENCY = 3`、`MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024`（20MB）、`ALLOWED_UPLOAD_MIME_TYPES = new Set(["image/png", "image/jpeg", "image/webp"])`。
  - 选文件后先逐一校验大小与 MIME，拒绝项汇总本地化错误提示，不发无效网络请求。
  - 使用轻量并发池（最多 3 个并发 worker）执行上传；维护 `isMountedRef` 与 `uploadAbortRef: AbortController`，若上传完成时组件已卸载或已中止，立即 `URL.revokeObjectURL` 不再 `setState`。
  - 抽象 `AssetUploadStrategy` 接口：
    ```ts
    export interface AssetUploadStrategy {
      upload(file: File, options: { signal?: AbortSignal }): Promise<AssetResponse>;
    }
    ```
    默认实现 `directMultipartUploadStrategy` 调用现有 `uploadAssetApiAssetsUploadPost`；同时预留 `createPresignedUploadStrategy(requestPresign, completeUpload)` 骨架（阶段 1 申请 Presigned URL → 阶段 2 `PUT` 直传对象存储 + 确认入库），待后端 Wave 2/3 上线直传接口后无缝切换。
  - `handleExportZip` 下载触发后，使用 `setTimeout(() => URL.revokeObjectURL(url), 60_000)` 延迟 60s 回收 ObjectURL，防止大 ZIP 文件尚未被浏览器下载管理器接管即被撤销。
- **画布高频路径微优化**：
  - `layerCompositing.ts`：`applyMaskedCompositeCached` 在缓存条目存在但 `revision`/`mask`/`inverted` 变化时，复用 `cached.result` Canvas（原地调整尺寸、清空并重绘），不再每次新建 `HTMLCanvasElement`。
  - `BlurHashCanvas.ts`：设置 `MAX_BLURHASH_CACHE_ENTRIES = 100`，命中时 `delete` + `set` 保持 LRU，超限时淘汰最旧条目并将淘汰 Canvas 宽高置 `0`。
  - `CanvasStage.tsx`：
    - 吸管 `handleSampleColor` 改为 `stage.toCanvas({ x: Math.floor(pointer.x), y: Math.floor(pointer.y), width: 1, height: 1, pixelRatio: 1 })` 仅光栅化 `1×1` 局部区域，替代整屏 `stage.toCanvas({ pixelRatio: 1 })`。
    - 画笔圆形光标位置不再通过高频 `setState` 触发 React 重渲染，改由 `brushCursorRef.current.style.transform = \`translate3d(${x}px, ${y}px, 0)\`` 直接驱动 GPU 合成层更新。
  - `StudioEditorPage.tsx`：`prefetchRevision` 维护 `prefetchedAssetUrlsRef = useRef<Set<string>>(new Set())`，已触发过预加载/解码的 URL 直接跳过，避免悬停历史节点时重复创建 `new Image()` 与解码。

## Risks / Trade-offs

- **风险 1：`EventSource` 携带 `last_event_id` Query 参数的后端兼容**
  - *权衡*：原生浏览器 `EventSource` 不允许自定义 `Last-Event-ID` HTTP 请求头。通过 `?last_event_id=...` 传递在后端尚未解析该参数时会被 FastAPI 安全忽略（零破坏），而一旦 `scale-api-sse-gateway` 合并即可立即生效。
- **风险 2：WebGL2 显存预算在超大单图下的边界**
  - *权衡*：若单张超大图（如 8K RGBA8 ≈ 256MB）本身达到预算上限，LRU 淘汰循环须保证至少保留当前正在渲染的 1 张纹理（即仅在 `textures.size > 0` 时淘汰其他旧纹理），避免死循环或刚上传即淘汰。
- **风险 3：ONNX 输出 logits 拷贝带来微小 CPU 分配**
  - *权衡*：SAM 低分辨率掩码为 `256×256` `Float32Array`（仅 `256KB`），拷贝耗时 `< 0.1ms`，换取彻底释放 ORT 内部 WASM/WebGPU Tensor 缓冲区（避免每分钟数百 MB 显存/堆泄漏），收益远大于成本。
- **风险 4：`QueryClient` `staleTime: 30_000` 与实时编辑一致性**
  - *权衡*：编辑器内实时变更均由 SSE 事件或本地 mutation 显式 `setQueryData` / `invalidateQueries` 驱动，不受 `staleTime` 阻塞；仅消除跨组件挂载与切回窗口时的无意义重复 GET 请求。

## Worktree Parallelization & Merge Contract

- **所属波次**：**Wave 1**（Wave 1 四个 100% 并行 worktree：`scale-frontend-resilience`、`scale-agent-vlm-async`、`scale-worker-provider-resilience`、`scale-db-storage-media`；`scale-api-sse-gateway` 归属 **Wave 2**）。
- **独占文件所有权**：
  - 允许修改：`frontend/src/**`（含单测与 i18n 文案）、`openspec/changes/scale-frontend-resilience/**`。
  - 禁止修改：`backend/**`、`nginx.conf`、`docker-compose*.yml`、`frontend/src/api/generated/**`、`frontend/package.json`（不新增依赖）。
- **跨 Worktree 软契约（零强依赖）**：
  - 与 `scale-api-sse-gateway`（Wave 2）：前端 SSE 重连附加 `?last_event_id=<id>`，且优雅容忍后端忽略该参数或返回标准 SSE `id:` 字段。
  - 与 `scale-db-storage-media`：前端 Batch 上传抽象 `AssetUploadStrategy`，默认保持现有 `POST /api/assets/upload` 多部分直传，预留 Presigned URL 两阶段接口供后续集成切换。
- **合并前门禁**：
  - `cd frontend && npx @biomejs/biome check src`
  - `cd frontend && pnpm typecheck`
  - `cd frontend && pnpm exec vitest run`
  - `cd frontend && pnpm build && pnpm check:bundle`
