## 1. CSS 基础 & 画布偏移

- [x] 1.1 在 `frontend/src/styles/apple-theme.css` 中将 `--panel-inspector-width` token 添加为 `288px`，并将 `.studio-canvas` 的 `right` 从 `352px` 改为 `304px`；验证：`pnpm tsc --noEmit` 通过且视觉上 Inspector 右侧面板与画布边缘无重叠（浏览器截图对比）。

- [x] 1.2 在 `apple-theme.css` 中为 `::-webkit-scrollbar` 添加细滚动条样式（宽 4px，透明 track，`rgba(255,255,255,0.15)` thumb），适用于 `.custom-scrollbar` 选择器；验证：Inspector 内容区滚动时滚动条细而不遮挡内容。

## 2. Inspector 面板重构

- [x] 2.1 在 `Inspector.tsx` 中移除 `expanded` state 及所有 `setExpanded` 调用；删除 `studio-inspector-toggle` 按钮；将 `GlassIsland` 的 `className` 中的宽度从 `w-80` 改为 `w-[288px]`；验证：≥900px 视口下 Inspector 始终完整显示，无展开/折叠按钮。

- [x] 2.2 将 Adjust 面板的三个分组（Light / Color / Details）各自包裹在 `<details open>` + `<summary>` 中，summary 显示分组标题和 chevron 图标；验证：点击分组标题能折叠/展开对应的 `ScrubberSlider` 列表，默认全部展开。

- [x] 2.3 在 Layers 面板中为每个 layer row 加 `draggable` 属性，实现 `onDragStart` / `onDragOver` / `onDrop` 处理函数，使用 `dataTransfer.setData("text/plain", layer.id)` 传递来源 layer id；drop 时计算目标 index 并调用扩展后的 `onReorderLayer(layerId, targetIndex: number)`；验证：拖拽一个图层到新位置后 layer 列表顺序立即更新，ChevronUp/Down 按钮仍可正常工作。

- [x] 2.4 在 `App.tsx` 中更新 `handleReorderLayer`（或直接传入 `useDocumentHistory` 的 `reorderLayer`）以支持 `(layerId: string, directionOrIndex: "up" | "down" | number)` 重载；验证：`pnpm tsc --noEmit` 通过，现有 "up"/"down" 调用路径编译无错。

## 3. AgentBar 视觉升级

- [x] 3.1 在 `AgentBar.tsx` 中将空闲态 GlassIsland 的 `min-w` 从 `min-w-[320px]` 改为 `min-w-[480px]`，`max-w` 从 `max-w-[500px]` 改为 `max-w-[600px]`；prompt input 的 `text-xs` 改为 `text-sm`；验证：空闲态宽度 ≥480px，输入文字在 14px 渲染。

- [x] 3.2 将 AgentBar 的 `bottom-16` 改为 `bottom-14`（56px），确保与 BottomBar（bottom-4，16px，高约 36px）之间有 ≥4px 视觉间距；验证：截图确认两个浮岛有明显层次分隔。

- [x] 3.3 在 `apple-theme.css` 的 `.studio-prompt, .studio-bottom` 规则中，将 `left: calc((100% - 272px) / 2)` 更新为 `left: calc((100% - 288px) / 2)`，以匹配新 Inspector 宽度；验证：AgentBar 和 BottomBar 在水平方向依然在画布区域居中。

## 4. BottomBar 重构

- [x] 4.1 在 `BottomBar.tsx` 中将 Fit / 50% / 100% / 200% 四个 `<button>` 替换为原生 `<select>` 元素，options 为 `Fit | 50% | 100% | 200%`，当前 zoom 非以上预设时追加一个 `disabled` option 显示当前百分比；`onChange` 触发对应的 `onZoomToFit()` 或 `zoomTo()`；验证：选择任意预设后画布 zoom 正确更新，非预设 zoom 时 select 显示当前值。

- [x] 4.2 将 Compare 按钮从 BottomBar 中移除，在 `App.tsx` 中新增一个 `<CompareButton>` 内联组件（或直接 inline JSX），用 `GlassIsland` 包裹，className 为 `studio-compare-btn fixed bottom-4 left-4 z-40`；将 `isComparing` / `setIsComparing` 从 `useViewportStore` 读取；验证：Compare 按钮出现在左下角，按住时画布进入对比模式，与 Toolbox 不重叠（Toolbox 位于 `left-4 top-1/2`，纵向不交叉）。

- [x] 4.3 在 `apple-theme.css` 的 `@media (max-width: 600px)` 断点内为 `.studio-compare-btn` 添加 `bottom: 80px; left: 12px`，避免与小屏底栏重叠；验证：600px 以下宽度 Compare 按钮不遮挡 BottomBar。

## 5. TopNav 紧凑化

- [x] 5.1 在 `TopNav.tsx` 中将品牌 Logo + Session Title 区域改为更紧凑布局：Logo 侧 `gap-2 pr-2`（原 `pr-3`），Session Title `max-w-[160px]`（原 `max-w-[200px]`）；验证：TopNav 整体长度略微缩短，小屏下不截断关键按钮。

- [x] 5.2 在 TopNav 右侧 Export 按钮旁添加 SSE 连接状态指示器（一个 2×2 dot，`bg-green-400` 表示已连接，`bg-zinc-500` 表示断开），通过 `isConnected` prop 控制；在 `App.tsx` 中将 `isConnected` 透传给 `TopNav`；验证：连接成功时 dot 为绿色，断开时为灰色，不影响 Export 按钮点击区域。

## 6. 验证 & 收尾

- [x] 6.1 运行 `cd frontend && pnpm biome check --write . && pnpm tsc --noEmit`；验证：零错误、零 lint 警告退出。

- [x] 6.2 在浏览器中打开应用，检查全部布局要素：TopNav 居中、Toolbox 垂直居中左侧、Inspector 288px 右侧面板、AgentBar ≥480px 底部居中、BottomBar zoom select 功能正常、Compare 按钮左下角独立浮岛；验证：无元素重叠，画布区域相比改动前有可见扩展。
