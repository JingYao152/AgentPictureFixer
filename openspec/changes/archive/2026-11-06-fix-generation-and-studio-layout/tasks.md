## 1. 真实生成链路

- [x] 1.1 梳理会话认证、资产访问、候选选择和任务结果接口，编写失败复现测试；运行 `cd backend && uv run pytest`。
- [x] 1.2 补齐云端及 mock 回退来源、错误和持久化结果的传递；运行 `cd backend && uv run pytest` 验证云端请求与回退分支。
- [x] 1.3 如修改后端 schema，运行 `pnpm gen:api` 更新生成客户端，并运行 `cd frontend && pnpm tsc --noEmit`。
- [x] 1.4 将编辑器接入真实会话、生成、SSE、候选和选择持久化，去除模拟结果；运行 `cd frontend && pnpm test` 验证提交、失败与候选选择。

## 2. 布局与验证

- [x] 2.1 调整浮动工具、生成入口和面板布局及画布 fit，运行 `cd frontend && pnpm tsc --noEmit` 并检查桌面和窄视口。
- [x] 2.2 运行 `just check`、`just test-backend` 和 `cd frontend && pnpm test`，修复本次变更导致的失败。
- [x] 2.3 启动应用，在配置真实服务时提交提示词并检查 Magpie 调用记录、真实候选与选图；同时验证断网或缺少凭据时回退提示。
