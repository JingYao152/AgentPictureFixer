## Why

当前前端页面沿用四浮岛（TopNav、Toolbox、Inspector、AgentBar + BottomBar）的"元素堆叠"模式，各区域缺乏视觉层级引导，Inspector 右侧面板收缩后没有恰当过渡，底部 AgentBar 与 BottomBar 相距太近且视觉权重相似，导致画布有效区域被切分得零碎。参考 Pixelmator Pro、Lightroom、DaVinci Resolve 等工业级图像编辑器，布局应强调**画布优先**（canvas-first），工具辅助元素应沉入边缘，同时提升 AI 提示栏的视觉焦点。

## What Changes

- **TopNav**：将品牌 Logo 与会话标题合并为更紧凑的中心对齐胶囊，左侧保留 Undo/Redo，右侧保留 Export；增加 session 状态指示器（连接状态 dot）。
- **Toolbox（左侧工具栏）**：增加工具分组分隔线；底部新增 Brush 工具占位；鼠标悬停时展开 tooltip 气泡（取代 `title` 属性），与 HIG 保持一致。
- **Inspector（右侧面板）**：面板改为固定宽度、全高（top-bar 以下到 bottom-bar 以上），取消 `expanded` 切换逻辑（≥900px 时始终展开）；层列表支持拖拽排序（使用原生 HTML5 drag API，不加新依赖）；Adjust 面板各组之间增加可折叠手风琴（`<details>` 元素）。
- **AgentBar**：从 `bottom-16` 上移为 `bottom-14`，使其在画布正下方居中浮动时与底栏拉开层次；空闲态宽度扩展为 `min-w-[480px] max-w-[600px]`，提示栏字号升为 `text-sm`，突出 AI 入口优先级；生成中状态（running/queued）加入工具名称与进度两行布局，改善信息密度。
- **BottomBar**：将 Fit / 50% / 100% / 200% 合并为单个 `<select>`（原生，不引入新依赖），释放水平空间；Compare 按钮移至左侧边缘固定小浮岛（`studio-compare-btn`，左下角），不再与 zoom 同排，减少认知负担。
- **全局 CSS（`apple-theme.css`）**：新增 `--panel-inspector-width: 288px`（从 `w-80=320px` 收窄至 288px 释放画布）；Studio canvas 偏移量跟随新宽度更新；新增 `custom-scrollbar` 滚动条样式（webkit thin scrollbar）。
- **响应式**：900px 断点以下 Inspector 仍可折叠，600px 断点以下工具栏变横向，逻辑不变，仅同步新尺寸常量。

## Capabilities

### New Capabilities

- `studio-layout/inspector-panel`: Inspector 面板布局规范——固定宽度 288px 全高展示、调整组可折叠、图层拖拽排序。
- `studio-layout/agent-prompt-bar`: AgentBar 视觉规范——空闲态最小宽度 480px，生成中两行进度布局，底部偏移与 BottomBar 拉开层级。
- `studio-layout/bottom-status-bar`: BottomBar 重构——zoom 合并为 select，Compare 按钮独立为 `studio-compare-btn` 小浮岛。

### Modified Capabilities

- `workspace-scaffold`: 更新 `studio-canvas` CSS 偏移量以匹配新 inspector 宽度 288px（`right: 304px`）和新底栏高度常量。

## Impact

- **文件变更**：`apple-theme.css`、`Inspector.tsx`、`AgentBar.tsx`、`BottomBar.tsx`、`TopNav.tsx`、`Toolbox.tsx`、`App.tsx`（调整 layout 相关 JSX）。
- **无新依赖**：拖拽使用原生 HTML5 drag API；zoom select 用 `<select>`；折叠用 `<details>`。
- **不涉及后端**：纯前端视觉/布局改动，不改 OpenAPI schema，不需要 `pnpm gen:api`。
- **Breaking**：`.studio-canvas` CSS class 的 `right` 偏移值变化会影响所有未来新增 panel 的参照计算，使用时需同步更新。
