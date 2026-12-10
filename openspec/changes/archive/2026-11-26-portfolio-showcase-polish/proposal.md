## Why

项目后端已经具备 28 个统一工具、三种 Agent 执行模式、VLM 观察与验证闭环、MCP Server、BYOK、PSD 互通和并发加固，但在面向面试官与作品集评审的前端直观体验与门面展示上存在明显穿帮：左下角 Provider 状态卡遮挡输入框、Plan 步骤裸露英文描述、能力词误翻为进行时、浅色模式黄字与透明抽屉可读性差、缩放条重复且使用原生 `<select>`、冷启动缺少真实摄影样图与根目录 `README.md`。本变更先完成视觉与文案止血，再进行重度前端精修与演示闭环建设，使作品在 3 分钟演示中达到 Apple Pro 级质感。

## What Changes

- **视觉与文案止血**
  - 移除左下角遮挡 `AgentBar` 的浮动 `ProviderCapabilityBadge` 卡片，改为不遮挡输入区的紧凑状态胶囊（支持按需展开详情）。
  - 将 `PlanReviewCard` 步骤标题映射为本地化中文/英文人类可读动作名及关键参数摘要，不再在默认视图裸露后端英文 ToolSpec 描述。
  - 修正 `ProviderCapabilityBadge` 能力名称中文翻译（移除“抠图中 / 生成中 / 放大中”等进行时误译）。
  - 新增高对比度浅色 warning 语义 token 与更高不透明度的浮层抽屉玻璃背板 token，修复浅色模式下的黄字与背景透出脏灰问题。
  - 合并 `BottomBar` 重复的缩放百分比展示，并将 `BottomBar` 缩放菜单与 `Inspector` 字体/混合模式选择从浏览器原生 `<select>` 升级为统一的 Apple HIG 自定义毛玻璃菜单组件（`GlassSelect`）。
- **重度精修与演示闭环**
  - 重构桌面端（≥900px）`AgentBar` 展开形态：对话流与计划确认卡片采用不遮挡画布主体区域的停靠/侧浮布局，折叠态保持简洁居中提示条。
  - 新增画布 AI 运行态视觉反馈：异步任务处于 `queued` 或 `running` 时，在艺术板区域叠加轻量级微光扫掠动效（遵守 `prefers-reduced-motion`）。
  - 为 `Inspector` 图层列表增加栅格图层微缩略图与文字图层排版图标，增强多图层及拆层结果的可视辨识度。
  - 在 `WorkspacePage` 新增 3 套内置真实摄影风格样图快速体验入口（人像光影、产品抠图/换景、夜景电影感调色），点击即创建带素材的编辑会话；在编辑器空对话态提供 3 条可点击的推荐 Prompt 快捷芯片。
  - 新增受环境开关 `DEMO_LOGIN_ENABLED`（默认 `false`）控制的演示账号一键登录能力：后端提供 `GET /api/auth/demo/status` 与 `POST /api/auth/demo/login`，开关开启时 `/login` 显示一键体验按钮；不改变既有账号体系与安全默认值。
- **门面与面试材料刷新**
  - 新增仓库根目录 `README.md`，包含架构概览图、精修后暗/浅色实拍截图、快速启动与 `just verify` 命令以及直达 `docs/interview/` 的索引。
  - 刷新 `docs/interview/index.md` 与相关证据卡，同步 28 个 `ToolSpec`、容器验收、MCP Server、BYOK、PSD 互通与并发加固事实。
- **契约边界**：不改变现有 `LayerDocument` JSONB 结构与 28 个 `ToolSpec` 参数契约；新增 Auth Demo 端点遵循 Contract-First OpenAPI 同步（`just gen-api`）。

## Capabilities

### New Capabilities

- `portfolio-demo-experience`: 内置摄影样图快速体验会话、编辑器快捷 Prompt 芯片、受开关控制的一键演示登录与仓库展示资产。

### Modified Capabilities

- `studio-layout`: 调整 Provider 能力提示为非遮挡状态胶囊、重构桌面端 `AgentBar` 展开态避免遮挡画布主体、合并 `BottomBar` 缩放控件并替换原生 `<select>` 为自定义毛玻璃选择器、新增图层缩略图与画布 AI 处理扫掠动效。
- `theme-system`: 补充语义化 warning 对比度 token 与浮层抽屉高不透明度玻璃表面 token，确保浅色与暗色双主题可读性。
- `surface-copy`: 约束 Plan 步骤卡片在默认视图展示本地化步骤名与参数摘要、能力名称使用准确名词且遵循静谧无废话文案规范。
- `auth-and-storage`: 新增默认关闭、由 `DEMO_LOGIN_ENABLED` 控制的演示账号状态查询与一键登录端点。

## Impact

- 前端：`frontend/src/styles/apple-theme.css`、新增 `GlassSelect` 组件、`BottomBar.tsx`、`TopNav.tsx`、`Inspector.tsx`、`AgentBar.tsx`、`PlanReviewCard.tsx`、`ProviderCapabilityBadge.tsx`、`CanvasStage.tsx`、`StudioEditorPage.tsx`、`WorkspacePage.tsx`、`AuthPage.tsx`、`frontend/src/i18n/locales/{zh-CN,en}.json`、内置示例图片静态资源与对应单元测试 / Playwright E2E。
- 后端：`backend/app/core/config.py`（`DEMO_LOGIN_ENABLED` 与演示账号配置）、`backend/app/api/auth.py`、`backend/app/schemas/auth.py`、OpenAPI 导出与前端 SDK 重新生成（`just gen-api`）。
- 文档：`README.md`、`docs/interview/`、更新 `docs/testing/screenshots/` 精修截图。
- 依赖：无新增第三方运行时依赖，复用现有 Tailwind CSS v4、Motion 与 Lucide 图标。
