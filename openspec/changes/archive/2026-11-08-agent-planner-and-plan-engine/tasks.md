## Phase 1 — LLM 规划器与计划装配（可独立评审）

> 本阶段只改“怎么规划”，不改执行语义；完成后可单独跑后端测试评审，再进入 Phase 2。

- [x] 1.1 扩展 `app/schemas/plan.py`：`PlanStatus` 增加 `queued`，`DAGStep.status` 增加 `waiting`/`queued`/`cancelled`；验证 `uv run pytest tests/test_schemas.py -q` 通过。
- [x] 1.2 在 `app/core/config.py` 增加 `planner_model`（默认 `codex/gpt-6.1-sol`）与 `planner_enabled`（默认 `True`）；验证 `uv run python -c "from app.core.config import settings; print(settings.planner_model, settings.planner_enabled)"` 输出配置值。
- [x] 1.3 新建 `app/agent/planner.py`：用 `convert_to_openai_function` 把每个 `ToolSpec.params_schema` 转成 OpenAI 工具签名，构造带缓存的 `ChatOpenAI.bind_tools`，实现 `build_canvas_context()` 与 `plan_with_llm(goal, context)`；验证单元测试断言工具名/描述/参数 schema 正确，且未配置模型时返回 `None`。
- [x] 1.4 在 `app/agent/plan.py` 实现纯函数 `assemble_steps`（自动编号、默认顺序依赖、初始状态）、`ready_steps`、`settle_status`、`cancel_remaining`、`needs_confirm`；验证单元测试覆盖默认依赖、显式依赖、就绪门控与终态汇总。
- [x] 1.5 改 `app/agent/graph.py`：`PlanGraphState` 增加 `use_llm` 与 `canvas_context`，plan 节点优先调用 `plan_with_llm`，失败/未启用时回退 `decompose_prompt_to_steps`，随后 `assemble_steps` + `validate_dag_plan`；验证现有 `tests/test_agent.py` 直接调用图时仍走回退路径并通过。
- [x] 1.6 改 `app/services/plan_svc.py` 的 `create_plan`：从当前 revision 生成画布摘要，传入 `use_llm=True` 与 `canvas_context`，按 `needs_confirm` 写入 `waiting`/`pending` 初始状态；验证 `uv run pytest tests/test_plans.py -q` 通过。
- [x] 1.7 Phase 1 门禁：运行 `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest tests/test_agent.py tests/test_plans.py tests/test_schemas.py -q`，全部通过后停止并评审。

## Phase 2 — 后端就绪执行引擎与 Worker 接力（可独立评审）

> 本阶段完成后，后端计划执行语义完整；前端仍用旧卡片，但 API 已可支撑下一步。

- [x] 2.1 将 `ExecutionPlan.base_revision_id` 改为可空，并新增 Alembic 迁移；验证 `uv run alembic upgrade head` 成功且 `uv run pyright` 无类型错误。
- [x] 2.2 补全 `apply_sync_tool_to_document` 的 12 个 `SYNC_DOCUMENT` 工具（`scale_layer`、`move_layer`、`reorder_layer`、`delete_layer` 等）；验证单元测试逐工具断言文档字段变化。
- [x] 2.3 用 `PlanService.advance_plan` 替换顺序执行：按 `ready_steps` 循环，同步步骤立即落 revision，异步步骤只创建一个 `ToolRun` + 入队 + 记录 `run_id`，每一步后持久化并发布 `plan_updated`，最后按 `settle_status` 收敛；验证单元测试覆盖同步链 `completed` 与异步步骤后的 `running`。
- [x] 2.4 实现 `PlanService.advance_after_tool_run(db, tool_run)`：按 `run_id` 更新步骤终态、推进新就绪步骤、收敛计划；在 `worker.execute_tool_job` 成功/失败后延迟导入调用；验证 worker 测试断言步骤终态与后继派发。
- [x] 2.5 增加 `QueueService.abort_tool_job`（ARQ abort 尽力而为、异常仅记录），取消计划时把 `pending`/`waiting` 步骤标记 `cancelled` 并取消仍在排队的 `ToolRun`；验证取消测试断言状态与不抛异常。
- [x] 2.6 增加 `GET /api/sessions/{session_id}/plans` 与 `POST .../{plan_id}/retry`，并让 `confirm` 使用 `advance_plan`；验证 API 测试覆盖列表倒序、重试重置失败步骤、取消后计划收敛。
- [x] 2.7 在 API 与 worker 两条路径统一发布 `plan_updated` 事件（`plan_id`、`status`、`steps`）；验证事件测试解码 Redis 消息并断言字段。
- [x] 2.9 增加周期对账：恢复已持久化但未入队的 ToolRun、未接力的终态和确认后未推进的计划；验证重复对账不创建重复逻辑运行记录。
- [x] 2.10 处理 Worker 执行中中断：安全标记失败并允许显式重试，阻止旧执行结果覆盖新状态；验证重投和迟到结果。
- [x] 2.8 Phase 2 门禁：运行 `cd backend && uv run ruff check . && uv run pyright && uv run pytest -q`，全部通过（168 tests、0 pyright errors、ruff clean、openspec strict valid）。

## Phase 3 — 前端实时计划卡与刷新恢复（可独立评审）

- [x] 3.1 运行 `cd frontend && pnpm gen:api`，确认 `types.gen.ts`/`sdk.gen.ts` 出现新计划状态、list/retry 端点；验证 `pnpm typecheck` 通过。
- [x] 3.2 扩展 `features/agent-bar/useSSE.ts` 的 `onPlanUpdated` 回调并处理 `plan_updated` 事件；验证类型检查通过且事件夹具能更新计划状态。
- [x] 3.3 改造 `PlanReviewCard`：每步状态徽章、`pending_confirm` 显示确认/取消、`running`/`queued` 显示取消、`failed` 显示重试，全部接真实 SDK；验证组件测试断言三种状态下的按钮集合。
- [x] 3.4 改 `StudioEditorPage`：挂载时拉取 `GET .../plans` 恢复最新未完成计划，SSE 事件原地更新，确认/取消/重试后刷新 session 查询；验证刷新页面时多步计划卡片恢复并显示已持久化状态。
- [x] 3.5 Phase 3 门禁：运行 `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test` 全部通过（46 tests）；手动冒烟需用户在真实浏览器中执行（创建会话 → 两步指令 → 确认 → 观察状态 → 刷新恢复）。

## Final Verification

- [x] 4.1 运行后端完整门禁：`cd backend && uv run ruff check . && uv run pyright && uv run pytest -q`，全部通过（168 tests、0 pyright errors、ruff clean）。
- [x] 4.2 运行前端完整门禁：`cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`，全部通过（46 tests、tsc clean、biome clean）。
- [x] 4.3 对照 `openspec/specs/tool-registry-and-dag-planner/spec.md` 与 `async-pipeline-and-provider/spec.md` 的每个 Scenario 做一次覆盖核对，记录验证方式（见下方覆盖表）。

### 4.3 Scenario 覆盖核对

`tool-registry-and-dag-planner` delta：

| Scenario | 验证方式 |
|---|---|
| Multi-step prompt decomposition | `test_agent.py::test_langgraph_multi_step_pending_confirm` + `test_plans.py::test_create_multi_step_plan_pending_confirm` |
| Single-step prompt direct plan | `test_agent.py::test_langgraph_single_step_auto_execute` |
| Planner unavailable falls back deterministically | `test_agent.py::test_langgraph_falls_back_when_llm_returns_none` |
| Model returns unknown or invalid tools | `test_agent.py::test_validate_unknown_tool_rejected` |
| Sequential step execution with SSE progress | `test_plan_engine.py` + `test_plans.py::test_confirm_and_execute_multi_step_plan`（`plan_updated` 字段断言） |
| Dependency-gated execution | `test_plan_engine.py::test_async_step_waits_and_worker_advances_once` |
| Synchronous chain completes in one pass | `test_plan_engine.py` 同步链断言 + `test_sync_document_tools.py` 12 工具 |
| Asynchronous step hands off and plan stays running | `test_plan_engine.py::test_async_step_waits_and_worker_advances_once` |
| Execution abort on step failure | `test_plan_engine_failure.py::test_failed_worker_blocks_downstream_and_retry_requeues` |
| Missing dependencies default to sequential / Explicit dependencies survive assembly / Unknown dependency rejected | `test_agent.py` 装配与校验测试 |
| Cancel remaining steps | `test_plan_engine.py::test_cancel_queued_job_and_pending_steps` + `test_cancel_does_not_cancel_running_job` |
| Retry a failed step | `test_plan_engine_failure.py` 重试新 run + `test_plans.py::test_retry_without_failed_step_returns_invalid_status` |
| Refresh restores the active plan | 前端 `StudioEditorPage.test.tsx::restores the newest open plan on mount after a refresh` |
| Plan update event | `test_plan_engine.py` 解码 Redis `plan_updated` + 前端 `updates the restored plan in place on plan_updated SSE events` |

`async-pipeline-and-provider` delta：

| Scenario | 验证方式 |
|---|---|
| Async step completion advances the plan | `test_worker.py::test_execute_tool_job_success` 接力断言 |
| Async step failure fails the plan branch | `test_worker.py::test_execute_tool_job_failure` + `test_plan_engine_failure.py` |
| Final async step settles the plan | `test_plan_engine.py` 终态收敛断言 |
| Orphaned run stays safe | `test_worker.py` 无 plan_id run 正常完成路径 |
| Process exits before enqueue | `test_plan_recovery.py::test_retry_enqueue_outside_lock_and_continue_after_failure`（mock Redis/DB） |
| Worker completion is not propagated | `test_plan_recovery.py::test_terminal_run_is_merged_and_duplicate_pass_is_harmless` |
| Plan advancement is interrupted | `test_plan_recovery.py::test_running_plan_with_pending_steps_is_advanced` |
| Interrupted worker attempt | `test_plan_recovery.py::test_running_expiry` + `test_worker.py::test_stopped_run_cannot_commit_results` / `test_running_redelivery_does_not_stop_live_run` |

备注：恢复类 Scenario 使用 mock 数据库与 Redis 验证控制流；真实 PostgreSQL 行锁 + Redis 故障注入的并发验证仍是已知未覆盖项（见 design.md Risks）。
