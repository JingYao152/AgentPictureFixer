## 1. 目录与 Agent

- [x] 1.1 定义三套内置配方和只读目录，校验参数边界及省略字段的序列化，运行 `just gen-api` 更新 SDK。运行 `cd backend && uv run pytest tests/test_agent_execution_modes.py tests/test_sync_document_tools.py -q`，核对目录与执行使用相同字段和值。
- [x] 1.2 接入 `auto` 单风格计划。运行 `cd backend && uv run pytest tests/test_agent_execution_modes.py tests/test_agent_mode_router.py tests/test_agent_ambiguity.py -q`，覆盖中英文匹配时跳过规划模型、活动图层不合法、疑问或否定指令不触发快捷路径、复合指令保留原文以及显式模式优先。

## 2. Inspector 与体验验收

- [x] 2.1 通过生成的 SDK 获取目录，在选中可编辑栅格图层时展示预设，复用调色提交。运行 `cd frontend && pnpm typecheck && pnpm test src/features/inspector/__tests__/Inspector.test.tsx src/features/canvas/__tests__/useDocumentHistory.test.tsx`，检查省略字段、一次提交、持续微调和撤销。
- [x] 2.2 在 `e2e/studio.spec.ts` 从同一组初始参数分别通过 Agent 和 Inspector 应用日系清新，核对已保存的图层参数、原素材 ID 及可见效果。启动本地应用后运行 `cd frontend && pnpm exec playwright test e2e/studio.spec.ts -g 'style preset'`。
