## Context

会话详情提供当前 `document` 与 Revision 0 `original_document`，历史列表的 `RevisionSummary` 提供父版本 ID。现有对比按钮按住时切换整张画布，客户端撤销栈在刷新或采用 Worker 版本时会重新建立。

## Goals / Non-Goals

首版聚焦一次已提交编辑的效果。分屏读取父版本与当前版本，共享视口，覆盖裁剪、图层变化和调色。

## Decisions

- **按需读取单个快照。** `GET /api/sessions/{session_id}/revisions/{revision_id}` 校验会话所有权与版本归属，返回版本摘要、`LayerDocument` 和渲染所需素材元数据。历史图层的素材沿用按用户鉴权的素材读取接口。前端用生成的 SDK 和 TanStack Query 按会话与版本 ID 缓存，只在打开分屏时读取父版本。
- **用一个 Konva Stage 对齐两份文档。** 两侧复用 `LayerRenderer` 与 WebGL2 调色，使用共同画布原点和同一平移缩放变换，并各自裁剪到文档边界。HTML 分割线接受拖动与方向键，保留现有按住 Compare 的入口。
- **分屏是视口状态。** 分割比例和开关为临时状态。使用已保存的当前版本，编辑输入在分屏期间暂停。若 Worker 或其他客户端提交了新版本，退出分屏并显示新版本。分屏状态与服务端快照分别由视口状态和查询缓存管理。

## Risks / Trade-offs

分屏期间需要绘制两份图层树。进入时挂载父版本渲染，离开时释放对应 WebGL 资源。裁剪改变文档尺寸时，以共同画布原点对齐，超出各自文档的区域显示画布背景。父版本或素材读取失败时显示加载失败状态，用户可退出对比。
