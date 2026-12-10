## Context

编辑器已有四个浮动区域：左侧 Toolbox、中央 Konva 画布、右侧 Inspector、底部 AgentBar。异步工具的执行链路已经完整：`POST /execute-tool` 校验 `ToolSpec` 参数并排队，worker 更新 ToolRun，SSE 推送进度与完成事件，`useSSE` 把当前任务交给 AgentBar，完成时刷新 session。Inspector 已有"调整/图层"两个标签，右侧 288px 面板常驻。

缺少的只是入口与参数控件。本变更只做前端，后端工具、参数 schema、SSE 与能力查询都不变。

## Goals / Non-Goals

**Goals:**

- 用户不写自然语言也能找到并运行异步工具。
- 选区类工具在没有选区时明确禁用；OCR Mock 时明确禁用文字提取。
- 参数就地编辑，运行状态与错误可见。
- 逻辑集中在一个可测试的面板组件，Inspector 保持展示型。

**Non-Goals:**

- 不新增后端工具、API 或数据库字段。
- 不做独立的 AI 工具浮动岛，不改动 Toolbox 的六个画布工具。
- 不做批量任务队列、历史记录或结果对比。
- 不在面板内重复 AgentBar 的进度条；进度继续由 AgentBar 统一展示。
- 不自动为每个工具生成预览图。

## Decisions

1. **把入口放在 Inspector 的第三个标签，而不是新增浮动岛。**
   - Inspector 已经常驻且宽度足够；新增第三个标签不改变画布 `studio-canvas` 偏移，也不增加新的浮层。
   - 替代方案：左侧 Toolbox 增加 AI 图标。否决原因：Toolbox 是画布工具切换器，混入异步任务会让"当前工具"语义混乱。
   - 替代方案：独立 AI 面板。否决原因：第五个浮动岛会压缩画布，且小屏更容易重叠。

2. **`AiToolsPanel` 自包含能力查询与执行 mutation。**
   - 组件接收 `sessionId`、`activeLayerId`、`selectionMaskId`、`activeTask`，自己查询 `/providers/capabilities` 并调用 execute-tool。
   - Inspector 只增加一个标签和透传 props；StudioEditor 只负责把已有状态传下来。
   - 替代方案：把执行逻辑放进 StudioEditor。否决原因：页面已经很大，参数与能力映射会继续膨胀。

3. **工具卡片由数据表驱动。**
   - 每个条目声明工具名、图标、i18n key、是否需要选区、是否需要活动图层、参数渲染类型。
   - 新增工具时只加一条定义；减少重复 JSX。

4. **能力状态用于禁用与披露，而不是隐藏工具。**
   - Mock 任务仍可运行（开发与演示需要），卡片显示"模拟"徽章。
   - `ocr` 解析到 Mock 时，"同时识别文字"复选框禁用并显示原因；因为该请求在后端会稳定失败。
   - 选区类工具没有 `selectionMaskId` 时禁用，并显示"先涂抹或点选"提示。
   - 能力查询失败时不禁用普通工具，只显示未知状态；后端仍会返回可读错误。

5. **进度复用 SSE 与 AgentBar。**
   - 面板不轮询 ToolRun，也不维护第二套进度条；`activeTask` 来自 `useSSE`。
   - 运行按钮在 `activeTask` 为 queued/running 或 mutation pending 时禁用，避免重复排队。
   - 完成后的 session 刷新由现有 `onCompleted` 处理，面板只清理本地错误。

6. **参数在卡片内就地编辑，提交时做最小校验。**
   - 提示词 `trim()` 后为空则禁用运行；与后端 `min_length=1` 对齐。
   - `include_text` 默认 `false`，与 `DecomposeLayersParams` 一致。
   - 超分使用 2x/4x 两个按钮，不引入新的滑块控件。
   - 选区工具传 `layer_id=activeLayerId` 与 `mask_asset_id=selectionMaskId`；没有活动图层或选区时禁用。

## Risks / Trade-offs

- [Inspector 标签变多，288px 下文字拥挤] → 使用图标 + 短标签，三个标签等宽；移动端已有 Inspector 隐藏/缩放策略。
- [能力查询失败导致状态未知] → 普通工具保持可用，只显示"状态未知"；OCR 开关在未知时保持可用，由后端返回明确错误。
- [SSE 断开时没有进度] → 面板显示已排队状态，AgentBar 仍显示连接状态；恢复后由 SSE 快照补齐。
- [同一个任务被重复点击] → mutation pending 与 activeTask 双重禁用。
- [工具参数变化导致卡片过期] → 卡片只覆盖现有稳定 schema；后端校验仍是最终防线。

## Migration Plan

纯前端增量，无迁移。合入后 Inspector 默认仍停在"调整"标签，AI 标签需要用户点击；不影响现有工作流。回滚只需移除第三个标签与面板。

## Open Questions

无。工具集合、参数与能力语义都来自现有 `ToolSpec` 与 `/providers/capabilities`。
