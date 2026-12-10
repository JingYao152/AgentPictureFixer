## Why

容器验收时 `text-layer.spec.ts` 暴露出一个交互时序缺陷：文本层提交后工具切回 Select，但 Konva 的命中图要到下一次画布绘制才包含该文本层。这段时间内的第一次指针事件会落到背景 Rect 上，双击文字无法重新进入编辑；当前只能靠 E2E 等待两帧绕开。既有 spec 已要求“双击文本层进入行内编辑”，该行为不应依赖一帧的绘制时序。

## What Changes

- 文本层在变为可交互（Select 工具激活且图层未锁定）时，同步刷新所在 Konva Layer 的命中图，使第一次指针事件即可选中或双击编辑。
- 移除 `frontend/e2e/text-layer.spec.ts` 中为规避该时序而加入的两帧等待，保留双击重开编辑的断言。
- 不改动 `LayerDocument`、API、SSE、工具名与保存路径；不改变文本层渲染结果。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `canvas-and-webgl`: 新增“Immediate text layer interactivity after tool switch”要求，规定文本层在工具切回 Select 后的第一次指针交互即可被命中，不依赖后续绘制或异步提交。

## Impact

- 前端：`frontend/src/features/canvas/TextLayerNode.tsx`（或 `LayerRenderer.tsx` 的节点引用路径）
- 测试：`frontend/e2e/text-layer.spec.ts`；补充文本层命中时序的组件测试
- 无后端、数据库、OpenAPI 或依赖变更
