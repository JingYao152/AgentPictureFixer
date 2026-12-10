## 1. Verify Schema 与白名单校验

- [x] 1.1 新增 `backend/app/schemas/verify.py` 定义 `VerifyVerdict`（`verdict: Literal["pass", "minor_fix", "needs_user_action"]`、`summary`、`issues`、`auto_fix_steps`、`suggested_actions`）与 `SYNC_REFINE_WHITELIST`（`adjust_color`、`move_layer`、`scale_layer`、`update_text_layer`、`set_layer_opacity`，上限 2 步）；验证：`cd backend && uv run pyright app/schemas/verify.py` 无错误

## 2. 两级验收服务与乐观锁微调

- [x] 2.1 新增 `backend/app/services/verify_svc.py` 实现 Level 1 确定性体检对比（文字越界、对比度 `< 2.5`、过曝/死黑恶化、`simulated` 标记）与 Level 2 VLM 前后缩略图对比验收；验证：`cd backend && uv run pytest tests/test_verify_loop.py -k level` 通过
- [x] 2.2 在 `verify_svc.py` 实现 `run_plan_verification`：校验 `verify_round == 0`、过滤非白名单异步工具、执行 `minor_fix` 前锁住 `EditSession` 校验 `current_revision_id == plan.completed_revision_id` 乐观锁、写入 `role="verify"` 的 `AgentMessage` 并更新 `verify_status` 与 `verify_round = 1`；VLM 异常时置 `verify_status = "skipped"` 且不改 `ExecutionPlan.status`；验证：`cd backend && uv run pytest tests/test_verify_loop.py` 覆盖并发冲突放弃写入、异步工具拦截、单轮上限与异常隔离

## 3. ARQ 任务注册与计划终态触发

- [x] 3.1 在 `backend/app/services/queue_svc.py` 新增 `enqueue_verify_job(session_id, plan_id)`（`_job_id = f"verify:{plan_id}"`），并在 `backend/app/worker/worker.py` 注册 `verify_plan_job` 到 `WorkerSettings.functions`；验证：`cd backend && uv run pytest tests/test_worker.py -k verify_job` 通过
- [x] 3.2 更新 `backend/app/services/plan_svc.py`：在计划启动执行时记录 `started_revision_id`，在计划到达 `completed` 时记录 `completed_revision_id`、先广播 `plan_updated` 再按条件入队 `verify_plan_job`（纯 `revert_revision` 或 `verify_round >= 1` 置 `skipped`）；验证：`cd backend && uv run pytest tests/test_plan_engine.py -k verify_trigger` 通过

## 4. SSE 推送与前端验收气泡

- [x] 4.1 在 `verify_svc.py` 持久化 `verify` 消息后通过 `publish_session_event` 广播 `event_type: "agent_message"`（含 `message` 与 `revision_updated`），并确认 `backend/app/api/events.py` 透传该事件；验证：`cd backend && uv run pytest tests/test_verify_loop.py -k sse` 通过
- [x] 4.2 更新 `frontend/src/features/agent-bar/useSSE.ts` 监听 `agent_message` 事件（刷新 `["agent-messages", sessionId]`，当 `revision_updated` 为真时刷新 `["session", sessionId]`，并在 `onOpen` 重连时同步刷新消息列表）；验证：`cd frontend && pnpm test -- useSSE` 通过
- [x] 4.3 更新 `frontend/src/features/agent-bar/AgentBar.tsx`、`StudioEditorPage.tsx` 与 `en.json` / `zh-CN.json`，渲染 `verify` 验收气泡状态徽标与最多 3 个可点击建议芯片；验证：`cd frontend && pnpm test -- AgentBar StudioEditorPage catalogues` 通过

## 5. 契约同步与全量验证

- [x] 5.1 运行 `pnpm gen:api` 同步 OpenAPI 与前端 SDK；验证：`cd frontend && pnpm typecheck` 通过
- [x] 5.2 运行全量门禁与 OpenSpec 校验；验证：`just verify && openspec validate add-agent-verify-loop --strict` 全部通过（注：全仓 `ruff check .` 仅在未修改的既有文件 `backend/app/providers/local_cv_adapter.py:228` 存在 `ANN401`，本次变更涉及文件 `ruff check` / `ruff format`、`pyright`、`pytest` 487 passed、`vitest` 134 passed、`eval` 11 passed / 17/17、`biome`、`tsc -b` 与 `openspec validate` 均通过）
