## 1. 数据模型与迁移

- [x] 1.1 新增 `backend/app/models/agent_message.py` 定义 `AgentMessage` ORM 模型（含 `(session_id, created_at)` 复合索引与 `plan_id`/`revision_id` `ON DELETE SET NULL` 外键），并在 `EditSession` 注册 `messages` 关系；验证：`cd backend && uv run pyright app/models/agent_message.py app/models/session.py` 无错误
- [x] 1.2 在 `backend/app/models/plan.py` 与 `backend/app/schemas/plan.py` 为 `ExecutionPlan` 增加 `started_revision_id`、`completed_revision_id`、`verify_status`（默认 `"none"`）、`verify_round`（默认 `0`）；验证：`cd backend && uv run pytest tests/test_plan_engine.py` 通过
- [x] 1.3 新增 Alembic 迁移 `backend/alembic/versions/0009_agent_messages.py` 创建 `agent_messages` 表并扩展 `execution_plans` 列；验证：`cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head` 成功（已在本地 PostgreSQL 5433 实库完成 `upgrade head -> downgrade -1 -> upgrade head` 往返验证）

## 2. 版本历史与 `revert_revision` 工具

- [x] 2.1 在 `backend/app/services/revision_svc.py` 新增 `list_revisions` 与 `revert_to_revision`（前进式追加版本，缺省目标时跳过已回滚节点防连续撤销乒乓）；验证：`cd backend && uv run pytest tests/test_revision_sync.py` 覆盖连续两次撤销不乒乓
- [x] 2.2 在 `backend/app/api/sessions.py` 新增 `GET /api/sessions/{session_id}/revisions` 与 `POST /api/sessions/{session_id}/revisions/{revision_id}/revert`（校验会话归属与跨会话 `session.revision_missing`）；验证：`cd backend && uv run pytest tests/test_revision_sync.py -k revert` 通过
- [x] 2.3 在 `backend/app/tools/defs.py` 注册第 26 个工具 `revert_revision`（`SYNC_DOCUMENT`，`RevertRevisionParams`），并在 `PlanService.advance_plan` 实现其执行分支；验证：`cd backend && uv run pytest tests/test_plan_engine.py -k revert` 通过

## 3. 规划器上下文补全与意图分流

- [x] 3.1 升级 `backend/app/agent/planner.py` 的 `build_canvas_context`，注入图层 `transform`、非零 `adjustments` 现值、文字层完整属性（截断放宽至 120 字）、活跃选区状态与最近 5 条 `Revision` 摘要；验证：`cd backend && uv run pytest tests/test_plan_engine.py -k context` 通过
- [x] 3.2 改造 `plan_with_llm` 返回显式 `PlannerOutcome(mode="plan" | "reply" | "unsupported" | "unavailable")`，支持最近 10 条 `AgentMessage` 历史窗口组装（含关联计划执行摘要），并更新 `backend/app/agent/graph.py` 仅在 `unavailable` 时回退 `DETERMINISTIC_RULES`；验证：`cd backend && uv run pytest tests/test_plan_engine.py tests/eval/test_runner.py` 通过

## 4. 对话 API 与原子回合服务

- [x] 4.1 新增 `backend/app/schemas/agent.py`（`AgentMessageResponse`、`CreateAgentTurnRequest`、`AgentTurnResponse`）与 `backend/app/services/agent_svc.py`（先释放 DB 连接调 LLM，再同事务原子写入 `user_message`、`ExecutionPlan` 与 `assistant_message`）；验证：`cd backend && uv run pyright app/schemas/agent.py app/services/agent_svc.py` 无错误
- [x] 4.2 新增 `backend/app/api/agent.py` 暴露 `GET /api/sessions/{session_id}/agent/messages` 与 `POST /api/sessions/{session_id}/agent/turns` 并挂载到 `backend/app/api/__init__.py`；验证：`cd backend && uv run pytest tests/test_agent_conversation.py` 覆盖纯回复、多步计划、失败无孤立消息与跨用户鉴权

## 5. 前端对话抽屉、版本历史与契约同步

- [x] 5.1 运行 `pnpm gen:api` 同步 OpenAPI 与 TypeScript SDK；验证：`git diff --exit-code frontend/src/api/generated/` 确认生成文件已更新且 `cd frontend && pnpm typecheck` 通过
- [x] 5.2 升级 `frontend/src/features/agent-bar/AgentBar.tsx` 为可折叠灵动岛对话抽屉（收起态保持 480–600px 宽与底部 ≥56px 间距，展开混排气泡、内嵌 `PlanReviewCard`、建议芯片与 `[已选区域]` 徽章），并在 `StudioEditorPage.tsx` 接入 `/agent/messages` 与 `/agent/turns`；验证：`cd frontend && pnpm test -- AgentBar StudioEditorPage` 通过
- [x] 5.3 在 `frontend/src/features/layout/TopNav.tsx` 与 `StudioEditorPage.tsx` 增加轻量版本历史浮层（调用 `/revisions` 与 `/revert`），并在 `en.json` / `zh-CN.json` 补齐全部文案键；验证：`cd frontend && pnpm test -- TopNav catalogues` 通过

## 6. 评测扩展与全量验证

- [x] 6.1 在 `backend/tests/eval/cases.json` 补充多轮增量调色、纯问答 `reply`、领域外拒绝与 `revert_revision` 用例；验证：`cd backend && uv run python -m tests.eval` 全部通过
- [x] 6.2 运行全量门禁与 OpenSpec 校验；验证：`just verify && openspec validate add-agent-conversation-and-revisions --strict` 全部通过（注：本变更涉及文件 `ruff` 0 问题，`pyright`/`biome`/`tsc`/`pytest` 424 项/`vitest` 130 项/`eval` 16 项及 `openspec validate` 均通过；全局 `ruff check .` 仅在未触碰的既有未跟踪文件 `app/providers/local_cv_adapter.py:228` 报 1 处 `ANN401`）
