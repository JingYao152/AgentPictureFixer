## 1. 面板与入口

- [x] 1.1 新增 `frontend/src/features/ai-tools/AiToolsPanel.tsx`，用数据表定义七个工具（去背景、拆层、消除选区、替换选区、替换背景、重打光、超分），包含名称、说明、图标、参数类型与可用条件；验证：`pnpm typecheck` 通过，组件可渲染七个条目。
- [x] 1.2 在 `Inspector` 增加第三个 "AI" 标签，保持现有"调整/图层"标签与内容不变；验证：`Inspector.test.tsx` 仍通过，并能点击 `inspector.aiTab` 显示面板。
- [x] 1.3 从 `StudioEditorPage` 向 `Inspector` 透传 `sessionId`、`activeLayerId`、`selectionMaskId` 与 `activeTask`；验证：编辑器测试渲染无报错，AI 标签能拿到当前会话与选区状态。

## 2. 能力与参数

- [x] 2.1 在面板内查询 `/providers/capabilities`，为 Mock 任务显示"模拟"徽章，能力未知时显示未知状态但不阻塞普通工具；验证：组件测试覆盖 mock、real、unknown 三种状态。
- [x] 2.2 当 `ocr` 为 mock-only 时禁用"同时识别文字"复选框并显示原因；验证：组件测试断言复选框 disabled 与提示文案。
- [x] 2.3 对选区类工具在无选区时禁用并显示"先涂抹或点选"；有掩码时启用；验证：组件测试覆盖禁用与启用两种状态。
- [x] 2.4 实现参数控件：`include_text` 复选框、三个提示词输入、2x/4x 分段按钮；空提示词时禁用运行；验证：组件测试断言空提示词不提交、非空提交带正确参数。
- [x] 2.5 选区与图层参数按后端 schema 填充：`erase_selection` / `replace_selection` 带 `layer_id` 与 `mask_asset_id`；`replace_background` 带 `layer_id`；验证：组件测试断言 execute-tool 调用参数。

## 3. 执行与反馈

- [x] 3.1 接入 `executeToolApiSessionsSessionIdExecuteToolPost`；提交中与 `activeTask` 为 queued/running 时禁用所有运行按钮；验证：组件测试模拟进行中的任务并断言按钮 disabled。
- [x] 3.2 请求失败时用 `resolveErrorMessage` 显示本地化错误，并恢复按钮；验证：组件测试覆盖失败路径。
- [x] 3.3 成功排队后清理错误并保持 AgentBar 的 SSE 进度路径不变，不在面板重复渲染进度条；验证：组件测试断言无第二种进度组件，现有 SSE 测试通过。

## 4. 文案与测试

- [x] 4.1 在 `zh-CN.json` 与 `en.json` 增加 AI 标签、七个工具名、说明、参数、状态与禁用提示；验证：i18n 目录测试通过，两语言键一致。
- [x] 4.2 新增 `frontend/src/features/ai-tools/__tests__/AiToolsPanel.test.tsx`，覆盖渲染、能力徽章、OCR 禁用、选区禁用、参数提交、进行中禁用、错误恢复；验证：`pnpm test` 全绿。
- [x] 4.3 更新 `StudioEditorPage.test.tsx` 的 SDK mock，加入 execute-tool 与能力查询，验证编辑器仍能渲染并打开 AI 标签；验证：该测试通过。

## 5. 验收

- [x] 5.1 前端门禁：`cd frontend && npx @biomejs/biome check --write src && pnpm typecheck && pnpm test`；验证：全部通过。
- [x] 5.2 确认没有后端/API 改动：`git diff -- backend/app backend/openapi.json` 无本变更引入的差异；验证：OpenAPI 未变更，无需 `pnpm gen:api`。
- [x] 5.3 手动或 Mock 环境冒烟：打开 AI 标签，运行去背景/拆层，确认 AgentBar 进度与完成刷新；无真实 API 与 Docker 时以组件测试替代；验证：记录冒烟结果。
