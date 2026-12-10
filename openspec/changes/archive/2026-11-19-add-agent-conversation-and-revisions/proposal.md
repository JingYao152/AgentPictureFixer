## Why

当前 AI 修图智能体仅支持单轮孤立指令（`POST /api/sessions/{session_id}/plans`）：LLM 既看不到图层坐标与调色现值，也无法记住上一轮对话，且只要模型未返回 `tool_calls` 就被当作失败回退到关键词规则或抛出 `422`。同时，后端虽已持久化 `Revision` 版本链，但缺少列表与回滚接口，用户和 Agent 都无法在多轮迭代中安全回退。

## What Changes

- 新增会话级多轮对话线程（`agent_messages` 表与 `GET /api/sessions/{session_id}/agent/messages`、`POST /api/sessions/{session_id}/agent/turns`），采用“先调 LLM、再同事务原子写入用户消息 + 计划 + 助手消息”的策略，避免网关超时留下孤立消息。
- 改造规划器返回显式 `PlannerOutcome`（`plan` / `reply` / `unsupported` / `unavailable`）：纯问答、诊断与反问澄清直接返回 `reply` 消息，不再误触发规则兜底；仅网关不可用时回退 `DETERMINISTIC_RULES`；领域外请求在 `/plans` 保持 `422 plan.instruction_unrecognized` 以兼容现有评测基线。
- 补全 `build_canvas_context`：注入每个图层的 `transform`、非零 `adjustments` 现值、完整文字属性（截断放宽至 120 字）、活跃选区状态与最近 5 条 `Revision` 摘要，并组装最近 10 条对话历史窗口，支持增量调色与指代消解。
- 新增第 26 个工具 `revert_revision`（`SYNC_DOCUMENT`）及 `GET /api/sessions/{session_id}/revisions`、`POST /api/sessions/{session_id}/revisions/{revision_id}/revert` 端点，采用前进式追加版本并跳过已回滚节点防连续撤销乒乓。
- 在 `execution_plans` 表预留 `started_revision_id`、`completed_revision_id`、`verify_status`、`verify_round` 字段，为后续视觉自检闭环提供版本锚点。
- 前端 `AgentBar` 升级为可折叠灵动岛对话抽屉（保持收起态 480–600px 宽与底部 ≥56px 间距），支持选区徽章联动与轻量版本历史回溯入口。

## Capabilities

### New Capabilities
- `agent-conversation`: 会话级多轮对话线程、原子消息持久化、意图分流（对话回复 vs DAG 计划）与多轮上下文窗口组装。

### Modified Capabilities
- `core-data-contract`: 新增 `agent_messages` 实体表与 `execution_plans` 生命周期追踪字段。
- `auth-and-storage`: 新增会话版本历史列表与前进式回滚 REST 端点。
- `tool-registry-and-dag-planner`: 新增 `revert_revision` 同步工具、补全画布上下文现值与历史摘要、区分 `reply` 与 `unavailable` 规划结果。
- `studio-layout`: `AgentBar` 升级为可折叠对话抽屉并增加选区徽章与版本历史入口。

## Impact

- 数据库与迁移：新增 `backend/app/models/agent_message.py`、扩展 `backend/app/models/plan.py`、新增 Alembic 迁移 `0009_agent_messages.py`。
- 后端服务与路由：新增 `backend/app/api/agent.py`、`backend/app/schemas/agent.py`、`backend/app/services/agent_svc.py`；更新 `sessions.py`、`revision_svc.py`、`tools/defs.py`、`agent/planner.py`、`agent/graph.py`、`services/plan_svc.py`。
- 前端与契约：运行 `pnpm gen:api` 同步 SDK；更新 `AgentBar.tsx`、`StudioEditorPage.tsx`、`TopNav.tsx`、`en.json`、`zh-CN.json`。
- 评测与测试：扩展 `backend/tests/eval/cases.json` 覆盖多轮指代、纯回复与撤销，保持现有 12 条基线全绿。
