## 1. 命中图刷新

- [x] 1.1 在 `frontend/src/features/canvas/TextLayerNode.tsx` 增加内部节点 ref，并通过 `useImperativeHandle` 继续把 `Konva.Text` 暴露给现有 Transformer；验证：`cd frontend && pnpm typecheck` 通过，文本层与变换相关测试仍全绿。
- [x] 1.2 新增 `useLayoutEffect`：当 `listening` 由 false 变为 true 时调用 `node.getLayer()?.drawHit()`，确保下一次指针事件前命中图已包含文本层；验证：手工或 E2E 中切回 Select 后立即双击文本可打开编辑器。

## 2. 回归测试

- [x] 2.1 删除 `frontend/e2e/text-layer.spec.ts` 中等待两帧的 `page.evaluate(requestAnimationFrame ...)` 代码块，保留双击重开编辑的断言；验证：先在未应用 1.1/1.2 的代码上运行该用例（可临时 stash）应失败，恢复修复后通过。
- [x] 2.2 运行 `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck && pnpm test`；验证：lint、类型检查与单测全部通过。
- [x] 2.3 在运行中的栈上执行 `cd frontend && PLAYWRIGHT_BASE_URL=<web> E2E_FRONTEND_URL=<web> E2E_REDIS_PORT=<redis> pnpm exec playwright test`；验证：6 个浏览器 E2E 全部通过，`text-layer.spec.ts` 不再依赖固定帧等待。
