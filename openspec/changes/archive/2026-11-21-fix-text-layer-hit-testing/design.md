## Context

文本层节点 `TextLayerNode` 用 `listening={activeTool === "select" && !layer.locked}` 控制命中。提交行内编辑时 `useTextEditing.finish` 在同一次 React 提交中把工具切回 `select`，但 Konva 的命中图由 Layer 的绘制流程更新：react-konva 的属性更新只安排一次 `batchDraw`，要等下一帧才重建 hit canvas。此前 `text-layer.spec.ts` 用两帧等待绕开了这个窗口；容器验收复现并确认了根因。

## Goals / Non-Goals

**Goals:**

- 工具切回 Select 后，文本层的第一次指针事件即可被命中：单击选中、双击重开编辑。
- 删除 E2E 中的两帧等待，让测试直接覆盖“第一次双击”契约。
- 修复限定在前端画布层，不改变文本渲染、文档、保存或 API。

**Non-Goals:**

- 不重构文本层的选中、变换或行内编辑状态机。
- 不改变其他图层的命中行为，也不改 Konva Layer 的组织方式。
- 不引入新的依赖或全局事件监听。

## Decisions

**决策 1：在 `TextLayerNode` 内，当 `listening` 转为 true 时同步调用所在 Layer 的 `drawHit()`。**

- 用一个内部 ref 持有 Konva 节点，并通过 `useImperativeHandle` 继续把节点暴露给父组件的 Transformer。
- `useLayoutEffect` 监听 `isListening`；转为 true 时取 `node.getLayer()` 并调用 `layer.drawHit()`。布局副作用在浏览器处理下一次指针事件之前执行，因此首击即可命中。
- 只重绘 hit canvas，不重绘场景，开销与图层数量成正比，且只在工具切换时发生一次。
- 备选：在 `useTextEditing.finish` 里 `batchDraw()`。已否决：仍是异步的下一帧绘制，无法消除窗口。
- 备选：等一帧后再启用 `listening`。已否决：只是把窗口换个位置，且第一次点击仍会丢失。
- 备选：给文本加透明命中矩形或自定义 `hitFunc`。已否决：命中的几何区域本身没有问题，问题是 hit canvas 未更新；额外节点还需要测量文本尺寸。

**决策 2：回归测试放在现有浏览器 E2E，而不是组件单测。**

- 删除 `frontend/e2e/text-layer.spec.ts` 的两帧等待后，Playwright 的 `dblclick` 会在提交后的同一任务内发出，稳定复现旧缺陷；修复后该用例直接验证“第一次双击”。
- 组件单测需要模拟 Konva 的 hit canvas，成本高于收益；E2E 已覆盖真实绘制链路。

## Risks / Trade-offs

- `drawHit()` 在节点尚未挂载 Layer 时可能无操作 → 以可选链和空值保护处理，布局副作用在挂载后运行。
- 同步重绘 hit canvas 会增加一次工具切换的绘制成本 → 只在 `listening` 由 false 变 true 时触发，内容层图层数很少，可忽略。
- ref 合并若处理不当会破坏 Transformer 的连接 → 保留现有 ref 类型，并用现有 E2E 的选中/变换路径验证。
- 依赖 Konva 的 `Layer.drawHit()` 公共 API → 当前主版本公开且稳定；如未来变更，组件测试与 E2E 会立即暴露。
