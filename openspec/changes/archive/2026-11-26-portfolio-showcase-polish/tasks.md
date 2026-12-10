## 1. 主题对比度、原生控件替换与布局止血

- [x] 1.1 在 `frontend/src/styles/apple-theme.css` 增加高对比度语义 token（`--color-warning-text`、`--color-warning-surface`、`--color-warning-border`、`--color-glass-popover`），修复浅色模式下的黄字提示与高透明抽屉发灰问题；验证：`cd frontend && npx @biomejs/biome check src && pnpm typecheck`
- [x] 1.2 实现无依赖 Apple HIG 自定义毛玻璃选择器组件 `frontend/src/components/ui/GlassSelect.tsx`（支持键盘导航、ARIA `combobox`/`listbox`、点击外部关闭及暗/浅主题）并补齐单元测试；验证：`cd frontend && pnpm test -- GlassSelect`
- [x] 1.3 合并 `frontend/src/features/layout/BottomBar.tsx` 重复缩放显示为 `[-] [百分比 ▾] [+]` 单组控件并接入 `GlassSelect`，同步将 `frontend/src/features/inspector/Inspector.tsx` 的混合模式与文字字体选择器切换为 `GlassSelect`；验证：`cd frontend && pnpm test -- BottomBar Inspector`
- [x] 1.4 移除 `frontend/src/features/agent-bar/ProviderCapabilityBadge.tsx` 左下角固定大卡片，改为 `TopNav` / `Inspector` 非遮挡紧凑状态胶囊（点击展开玻璃明细浮层），修正能力名称中英文静态名词（移除“抠图中/生成中/放大中”等进行时）并补齐单测；验证：`cd frontend && pnpm test -- ProviderCapabilityBadge TopNav catalogues`
- [x] 1.5 新增 `formatPlanStepSummary` 本地化映射并在 `frontend/src/features/agent-bar/PlanReviewCard.tsx` 默认视图展示本地化中文/英文步骤名及关键参数摘要（不再裸露后端英文描述），补齐单测；验证：`cd frontend && pnpm test -- PlanReviewCard`

## 2. 编辑器重度视觉精修（不挡画布、微缩略图、扫描动效）

- [x] 2.1 重构 `frontend/src/features/agent-bar/AgentBar.tsx` 桌面端（≥900px）展开布局为侧停靠/限宽（≤380px）非居中遮挡面板，支持 Escape 折叠并保留输入草稿，使用高不透明度 `--color-glass-popover` 背板，更新对应测试；验证：`cd frontend && pnpm test -- AgentBar StudioEditorPage`
- [x] 2.2 在 `frontend/src/features/inspector/Inspector.tsx` 图层列表中为栅格图层添加带棋盘格底纹与占位回退的缩略图预览、为文字图层添加带字体颜色的排版徽标，补齐测试；验证：`cd frontend && pnpm test -- Inspector`
- [x] 2.3 在 `frontend/src/features/canvas/CanvasStage.tsx` 为异步 `queued`/`running` 状态叠加艺术板内 `pointer-events-none` 微光扫掠动效（遵守 `prefers-reduced-motion: reduce` 退化规则），补齐测试；验证：`cd frontend && pnpm test -- CanvasStage StudioEditorPage`

## 3. 冷启动样图、快捷芯片与受控一键 Demo 登录

- [x] 3.1 后端在 `backend/app/core/config.py`、`backend/app/schemas/auth.py`、`backend/app/api/auth.py` 新增默认关闭的 `DEMO_LOGIN_ENABLED` 配置与 `GET /api/auth/demo/status`、`POST /api/auth/demo/login` 端点，补齐开关关闭返回 403 与开启颁发 httpOnly cookie 的单测，并同步生成前端 SDK；验证：`cd backend && uv run pytest tests/test_auth.py && cd .. && just gen-api`
- [x] 3.2 在 `frontend/src/pages/auth/AuthPage.tsx` 查询 `/api/auth/demo/status`，仅在 `enabled: true` 时展示一键体验演示账号按钮并支持点击直达 `/workspace`，补齐单测；验证：`cd frontend && pnpm test -- AuthPage`
- [x] 3.3 在 `frontend/public/samples/` 内置 3 张压缩优化的真实摄影风格样图（人像光影、产品场景、夜景电影感，总计 <1.2MB），在 `frontend/src/pages/workspace/WorkspacePage.tsx` 提供无废话的 3 张快速体验示例卡（点击自动上传并创建会话进入编辑器），并在 `AgentBar` 空对话态展示 3 条本地化快捷 Prompt 芯片；验证：`cd frontend && pnpm test -- WorkspacePage AgentBar catalogues`

## 4. 仓库门面、面试材料同步与全量视觉验收

- [x] 4.1 编写仓库根目录 `README.md`（产品定位、混合执行架构图、精修后暗/浅色截图、本地与 Docker 启动命令、`just verify` 门禁以及直达 `docs/interview/index.md` 的技术深挖导航）；验证：`test -f README.md && rg -n "just verify|docs/interview/index.md" README.md`
- [x] 4.2 刷新 `docs/interview/index.md` 与对应证据卡（同步 28 个 `ToolSpec`、容器验收、MCP Server、BYOK、PSD 互通与并发加固事实）；验证：`rg -n "28" docs/interview/index.md && ! rg -n "26 个 ToolSpec|尚未完成" docs/interview/index.md`
- [x] 4.3 补充并执行前端 Playwright 视觉与布局回归（验证无遮挡边界框、自定义 `GlassSelect` 交互、样本一键进入、浅/暗双主题截图刷新到 `docs/testing/screenshots/`）；验证：`cd frontend && pnpm exec playwright test`
- [x] 4.4 执行完整质量门禁确认前后端类型、格式、单测与 Agent 离线评测全部通过；验证：`just verify`
