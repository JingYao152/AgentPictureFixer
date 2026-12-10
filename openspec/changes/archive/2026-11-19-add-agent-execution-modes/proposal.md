## Why

当前 AI 修图智能体只有一种执行策略：一次性生成 DAG 计划，再经确认或单步自动执行。简单、探索式的编辑（例如「先提亮一点看看」「按效果继续调」）也要走完整规划，无法在执行一步后根据画布反馈决定下一步；而多步、异步任务又需要计划卡与 HITL 保护。把 ReAct 与 Plan-And-Execute 做成两种显式可选、可自动路由的执行模式，可以让 Agent 按任务复杂度选择策略，并把「思考 → 工具 → 观察」过程变成可展示、可评测的证据链。

## What Changes

- 新增执行模式契约：`POST /api/sessions/{session_id}/agent/turns` 增加可选 `mode`（`auto` / `react` / `plan`），缺省 `auto`；响应返回 `resolved_mode`、`iterations`、`stop_reason`，消息 `meta` 持久化请求模式与实际执行轨迹。
- 新增 **ReAct 模式**：单次只调用一个工具，执行同步工具后读取最新画布摘要与修订号作为 observation，再决定下一步；最多 6 轮，重复相同工具超过 2 次即停止；最终返回文本总结或单步计划。
- 新增 **Plan-And-Execute 模式**：复用现有 LangGraph DAG 规划、校验、计划确认与执行器；单步计划仍自动执行，多步仍要求确认。现有 `POST /plans` 行为不变。
- 新增 **自动路由**：`auto` 默认保持现有 Plan-And-Execute 行为；当指令明确要求「先试一步、看效果再继续」等迭代式编辑时选择 ReAct；目标不明确或属于咨询类问题时返回追问/建议，不创建计划。显式选择 `react` 或 `plan` 时不做自动改写。
- ReAct 只自动执行 `SYNC_DOCUMENT` 工具；遇到 `ASYNC_WORKER` 工具时停止循环，转为单步计划交接，避免长时间阻塞对话请求。
- 新增 ReAct 轨迹与 SSE：每次迭代发布 `agent_step` 事件（轮次、工具、状态、修订、观察摘要）；前端 AgentBar 增加模式选择器与 ReAct 步骤列表，PlanReviewCard 继续用于计划模式。
- 新增离线评测与测试：固定指令覆盖两种模式、自动路由、迭代上限、重复工具停止、异步交接、失败保留已有修订；前端覆盖模式选择与轨迹渲染。
- 不改变 `LayerDocument`、ToolRegistry 中已注册的 ToolSpec、Provider 适配层与画布渲染契约。

## Capabilities

### New Capabilities

- `agent-execution-modes`: 执行模式选择与自动路由、ReAct 推理-行动-观察循环、Plan-And-Execute 复用、异步工具交接、轨迹持久化/SSE、前端模式选择与轨迹展示、守卫与评测。

### Modified Capabilities

- `agent-conversation`: `POST /agent/turns` 的请求/响应增加执行模式与轨迹字段；缺省行为保持向后兼容。目标不明确时的追问规则在该能力中已有描述，本变更补充 `auto` 路由下的具体触发条件。

## Impact

- 后端新增：`backend/app/agent/react.py`（ReAct 状态机）、`backend/app/agent/mode_router.py`（自动路由）、`backend/tests/test_agent_react.py`、`backend/tests/test_agent_mode_router.py`、`backend/tests/eval/cases/agent-modes.json`。
- 后端修改：`app/services/agent_svc.py`（模式分流、轨迹持久化、异步交接）、`app/schemas/agent.py`（`mode`/`resolved_mode`/`iterations`/`stop_reason`）、`app/api/agent.py`（透传与错误映射）、`app/agent/planner.py`（复用画布摘要与工具绑定）、`app/services/plan_svc.py`（复用同步工具执行/修订提交）、`app/api/events.py`（`agent_step` 事件）。
- 前端修改：`features/agent-bar/AgentBar.tsx`（模式选择器、ReAct 轨迹）、`pages/editor/StudioEditorPage.tsx`（发送 mode、处理 `agent_step`）、`features/agent-bar/useSSE.ts`、`i18n/locales/{zh-CN,en}.json`、`api/generated/`（`pnpm gen:api`）。
- 数据库：复用 `agent_messages.meta` JSONB 持久化轨迹，不新增列/迁移；`execution_plans` 结构不变。
- 测试与文档：`backend/tests/eval/`、前端 Vitest、Playwright 手动验收；`ARCHITECTURE.md` 与 `docs/interview/` 补充两种模式的说明与取舍。
- 兼容性：`mode` 缺省时现有客户端行为不变；`POST /plans`、计划卡、单步自动执行语义保持不变。
