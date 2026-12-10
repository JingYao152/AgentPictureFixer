## Why

当前 `plan_graph` 在 `execute` 节点后即单向结束，Agent 无法检查执行结果是否出现文字越界、对比度过低、过曝恶化或局部重绘瑕疵，用户只能手动发现问题并重新输入指令。需要引入有界、异步、并发安全的视觉自检闭环，在不阻塞画布刷新且不失控烧钱的前提下自动完成低成本微调或给出明确修复建议。

## What Changes

- 在 `ExecutionPlan` 到达 `completed` 且关联对话轮次、`verify_round == 0` 时，异步入队 ARQ 任务 `verify_plan_job`（`_job_id = f"verify:{plan_id}"`），独立于 `ToolRun` 与用户队列配额，不阻塞画布刷新。
- 实现两级验收流水线：
  - **Level 1（确定性规则体检）**：对比 `started_revision_id` 与 `completed_revision_id` 的 `ImageDiagnostics`，检测新增文字越界、文字对比度 `< 2.5`、过曝/死黑恶化及 `simulated=True` Mock 降级。
  - **Level 2（VLM 视觉验收）**：对比执行前后缩略图与体检指标，输出结构化 `VerifyVerdict`（`pass` / `minor_fix` / `needs_user_action`、一句话中文结论、问题列表与最多 3 个快捷建议芯片）。
- 严格限制自动微调边界：`max_verify_rounds = 1`，仅 `minor_fix` 允许自动执行 ≤ 2 步 `SYNC_DOCUMENT` 白名单工具（`adjust_color`、`move_layer`、`scale_layer`、`update_text_layer`、`set_layer_opacity`），绝不自动重跑高成本异步生图/重绘。
- 执行自动微调前校验 `session.current_revision_id == plan.completed_revision_id` 乐观锁，若用户在验收期间已手动编辑画布则放弃写入并降级为建议消息；Verify 自身异常仅置 `verify_status = "skipped"`，不影响已完成计划状态。
- 扩展 SSE 事件流新增 `event_type: "agent_message"`，实时推送 `role="verify"` 验收消息与 `revision_updated` 标志；前端对话抽屉展示验收气泡与可点击建议芯片。

## Capabilities

### New Capabilities
- `agent-verify-loop`: 计划完成后的异步两级视觉验收、有界同步微调（最多 1 轮）、乐观锁防覆盖与失败隔离机制。

### Modified Capabilities
- `async-pipeline-and-provider`: `WorkerSettings.functions` 注册 `verify_plan_job`；SSE 事件流新增 `agent_message` 事件类型。
- `studio-layout`: `AgentBar` 对话抽屉渲染 `verify` 验收气泡与快捷建议芯片。

## Impact

- 后端 Worker 与服务：新增 `backend/app/services/verify_svc.py`、`backend/app/schemas/verify.py`；更新 `backend/app/worker/worker.py`、`backend/app/services/plan_svc.py`、`backend/app/services/queue_svc.py`、`backend/app/api/events.py`。
- 前端与本地化：更新 `frontend/src/features/agent-bar/useSSE.ts`、`AgentBar.tsx`、`StudioEditorPage.tsx`、`en.json`、`zh-CN.json`。
- 依赖与迁移：复用 `add-agent-conversation-and-revisions` 预留的 `execution_plans` 字段与 `add-vlm-canvas-observation` 的 `vision_observe_svc`，不新增数据库迁移。
