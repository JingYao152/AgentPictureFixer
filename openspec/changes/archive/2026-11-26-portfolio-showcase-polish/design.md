## Context

See `proposal.md` for motivation. 当前编辑器已有完整暗/浅色主题 token、4 个悬浮毛玻璃岛、`AgentBar`（支持 auto / react / plan 与 `@图层` 提及）、`PlanReviewCard`、`ProviderCapabilityBadge`、`Inspector`（调整/图层/AI 三标签）、`BottomBar` 与 `WorkspacePage`。实测截图暴露出 5 处视觉/文案穿帮，同时缺少面向作品集演示的冷启动样图、画布处理光效、图层缩略图和门面 `README.md`。所有改动必须保持 `LayerDocument`、28 个 `ToolSpec` 与 TanStack Query / Zustand 状态边界不变。

## Goals / Non-Goals

**Goals:**
- 消除编辑器任意断点下的悬浮岛遮挡与原生 `<select>` 割裂感，在暗色与浅色模式下均达到高对比可读性。
- 在桌面端（≥900px）展开 Agent 对话或计划审查卡时，保持画布主体区域可见，支持演示「指令 → 实时改图」过程。
- 提供零门槛冷启动体验：内置 3 组摄影样图模板、空对话快捷 Prompt 芯片、以及受环境开关控制的 Demo 一键登录。
- 补齐根目录 `README.md` 与最新 `docs/interview/` 证据卡及精修截图，构成完整的面试/作品集交付面。

**Non-Goals:**
- 不新增或修改任何 `ToolSpec` 参数契约与 `LayerDocument` schema 字段。
- 不引入第三方 UI 组件库（如 Radix/Antd/MUI）；自定义毛玻璃下拉选择器使用轻量无依赖 React + Motion 组件实现。
- 不在 `DEMO_LOGIN_ENABLED=false`（默认）时放宽任何认证或注册安全策略。
- 不在本变更中清理历史分支、worktree 或归档旧 OpenSpec 变更（归入阶段二 `tech-debt-consolidation`）。

## Decisions

### 1. Provider 能力状态披露的落位
- **Decision**: 移除 `ProviderCapabilityBadge` 的 `fixed bottom-16 left-4` 浮动卡，改为紧凑状态胶囊（置于 `TopNav` 右侧导出按钮旁或 `Inspector -> AI` 顶部），默认仅以轻量指示器展示是否含模拟能力，点击弹出浮层查看每个任务的真实/模拟映射明细。
- **Rationale**: 彻底消除左下角与 `AgentBar` 和 `Compare` 按钮的空间冲突，同时满足既有 `provider-registry` 规格中「向用户披露真实与模拟任务映射」的要求。
- **Alternatives considered**: 仅把 `ProviderCapabilityBadge` 上移到 `bottom-28` → 仍会压住画布左下角与宽幅图片。

### 2. 桌面端 `AgentBar` 展开态布局（不挡画布主体）
- **Decision**:
  - 折叠态：保持底部居中悬浮输入条（`480px–600px`，距 `BottomBar` ≥56px），空对话时上方以轻量化一行展示 3 个可点击快捷 Prompt 芯片。
  - 展开态（桌面端 ≥900px）：对话流与内联 `PlanReviewCard` 停靠在画布左侧工具栏右侧（或左下角紧凑抽屉，宽度 `340px–380px`、最高不超过视口 `56vh`），或者切换为可折叠的左侧悬浮面板，使艺术板中央主体视觉区保持无遮挡；窄屏（<900px）维持居中限高抽屉。
- **Rationale**: 面试演示中用户最希望同时看到「右侧/左侧 Agent 计划与 ReAct 轨迹推进」与「中央画布实时变化」，避免居中高抽屉盖住整张图。
- **Alternatives considered**: 将对话移入右侧 `Inspector` 第四个标签 → 会导致无法同时观察 Agent 调色结果和右侧 11 参滑块/图层变化。

### 3. Apple HIG 自定义毛玻璃选择器（`GlassSelect`）与缩放条整合
- **Decision**:
  - 新增通用无依赖组件 `frontend/src/components/ui/GlassSelect.tsx`（支持键盘 `ArrowUp/ArrowDown/Enter/Escape`、`aria-haspopup="listbox"`、点击外部关闭、主题 token 适配与 Motion 弹簧展开），统一替换 `BottomBar` 缩放下拉、`Inspector` 混合模式与字体下拉的原生 `<select>`。
  - `BottomBar` 移除左侧冗余的缩放显示，改为 `[-] [65% ▾] [+]` 单组紧凑控件：点击中间百分比胶囊打开预设菜单（适应屏幕 / 50% / 100% / 200%）。
- **Rationale**: 解决暗色/浅色下浏览器原生下拉菜单违和及两个 `65%` 并排冗余的问题，同时保持可访问性与零额外依赖。
- **Alternatives considered**: 引入 `@radix-ui/react-select` → 增加依赖体积且本场景仅需 3 处简单单选菜单。

### 4. 浅色模式对比度与浮层玻璃背板 Token
- **Decision**: 在 `apple-theme.css` 增加语义 token：
  - `--color-warning-text`（暗色 `#ffd60a`，浅色 `#9a6700`）与 `--color-warning-surface` / `--color-warning-border`（用于模拟能力提示与温和告警，替代直接将 `--color-accent-amber` 用作浅色文字）。
  - `--color-glass-popover`（暗色 `rgba(24, 24, 28, 0.88)`，浅色 `rgba(255, 255, 255, 0.92)`）用于对话抽屉、计划卡、历史弹窗和 `GlassSelect` 菜单，防止底图穿透导致文字发灰。
- **Rationale**: 遵循 `theme-system` 的语义 token 架构，不写组件级硬编码颜色。

### 5. Plan 步骤本地化与参数摘要
- **Decision**: 在前端新增纯函数 `formatPlanStepSummary(step, t)`，将 28 个已知 `tool_name` 映射到 i18n 中文/英文动作名，并提取 1–2 个高信号参数（如 `exposure`、`temperature`、`scale`、`blend_mode`、`prompt` 截断前 24 字）拼成紧凑副标题；未知工具名安全回退到 `step.description`。
- **Rationale**: 保持后端 `ToolSpec.description` 为稳定英文面向 LLM 的契约，不在后端硬塞多语言文案，由前端按当前活跃语言渲染。

### 6. 图层微缩略图与画布 AI 扫描动效
- **Decision**:
  - 图层缩略图：在 `Inspector` 图层行中为 `kind === "raster"` 图层渲染 `32×32` 圆角棋盘格底纹缩略图（复用已有可缓存的 `/api/assets/{id}/content` URL，`loading="lazy"` + 占位回退）；`kind === "text"` 显示带图层字体颜色预览的 `T` 徽标。
  - AI 扫描动效：当 `activeTask.status` 为 `queued` 或 `running` 时，在 `CanvasStage` 的艺术板边界内覆盖一层纯 CSS/Motion `pointer-events-none` 斜向渐变扫掠层，并在 `@media (prefers-reduced-motion: reduce)` 下退化为静态柔和描边脉冲。
- **Rationale**: 零 WebGL 额外上下文开销（契合此前刚加固的 WebGL 资源上限），视觉效果显著且不干扰鼠标交互。

### 7. 内置真实摄影样图模板与受控一键 Demo 登录
- **Decision**:
  - 样图模板：在 `frontend/public/samples/` 内置 3 张高质量无版权/自制真实质感摄影风格样例图（体积控制在单张 ≤400KB，WebP/JPEG），在 `WorkspacePage` 展示为 3 张紧凑示例卡片（标题 + 缩略图，无营销长段落，遵守 `surface-copy`）。点击某卡片时，前端 `fetch` 对应样例文件 → 复用现有 `POST /api/assets/upload` + `POST /api/sessions` 创建真实会话并跳转编辑器，自动带上对应领域的初始推荐 Prompt 芯片。
  - 受控一键 Demo 登录：后端新增配置 `DEMO_LOGIN_ENABLED: bool = False`、`DEMO_USER_EMAIL`、`DEMO_USER_DISPLAY_NAME`；新增 `GET /api/auth/demo/status` 返回 `{ enabled: bool }`，新增 `POST /api/auth/demo/login` 在开启时幂等创建/查找演示用户并颁发标准 `access_token` httpOnly cookie（关闭时返回 HTTP 404/403，不暴露演示账号）。
- **Rationale**: 复用现有资产上传与会话创建链路，无需后端新增模板表或迁移；演示登录默认关闭，零安全回归风险。

## Risks / Trade-offs

- [自定义 `GlassSelect` 破坏现有测试中 `getByRole('combobox')` 或 `selectOptions` 选择器] → 在组件上提供标准 ARIA `role="combobox"` / `aria-label` 与清晰的 `role="listbox"` / `role="option"`，并同步更新关联单测与 Playwright E2E。
- [展开 `AgentBar` 改为侧停靠后在小屏笔记本（如 1024px–1280px）上与画布边缘重叠] → 在 `1024px` 断点实测几何留白，控制展开面板最大宽度 `360px` 并保留随时折叠按钮与 Escape 快捷键。
- [内置样图增大前端静态产物体积] → 使用优化压缩后的 JPEG/WebP（总计 <1.2MB），放于 `public/samples/` 按需加载，不打入 JS bundle。
- [Demo 账号公网误开导致数据互相干扰] → 默认 `DEMO_LOGIN_ENABLED=false`，仅在文档中注明用于本地/受控演示环境开启，并沿用既有 per-user 限流与队列上限。
