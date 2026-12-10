## Context

在 `add-agent-conversation-and-revisions`（多轮对话与版本锚点）和 `add-vlm-canvas-observation`（缩略图渲染与 `ImageDiagnostics`）就绪后，本变更补齐闭环的最后一环：计划完成后的异步视觉自检与有界同步微调。详见 `proposal.md`。

## Goals / Non-Goals

**Goals:**
- 在计划完成后异步执行两级验收（Level 1 确定性体检 + Level 2 VLM 前后对比），不阻塞画布刷新。
- 严格限制自动微调为最多 1 轮、最多 2 步 `SYNC_DOCUMENT` 白名单操作，防止死循环与高成本重绘失控。
- 通过 `completed_revision_id` 乐观锁保护用户并发编辑，并隔离 Verify 异常不影响已完成计划。

**Non-Goals:**
- 不在 DAG 步骤之间暂停做逐帧验收（仅在计划 `completed` 后触发一次）。
- 不自动重跑 `generate_image`、`inpaint`、`replace_background` 等高成本异步工具。

## Decisions

### 1. 独立 ARQ 任务 `verify_plan_job` 而非 `ToolRun`
- **选择**：在 `WorkerSettings.functions` 注册 `verify_plan_job`，使用 `_job_id = f"verify:{plan_id}"` 去重入队，不创建 `ToolRun` 记录。
- **理由**：`ToolRun` 会占用 `USER_MAX_QUEUED_RUNS` 配额并触发 `AgentBar` 进度条锁定面板；Verify 应作为后台静默验收，允许用户在画布上继续操作。

### 2. 严格白名单 + `max_verify_rounds = 1`
- **选择**：`auto_fix_steps` 仅允许 `adjust_color`、`move_layer`、`scale_layer`、`update_text_layer`、`set_layer_opacity` 五个同步工具，且最多 2 步；执行后将 `plan.verify_round` 置为 `1`，`action_summary` 标记为 `Agent auto-refine`。
- **理由**：同步工具耗时 <20ms、零模型费用且可随时通过 `Revision` 撤销；异步工具若自动重跑既慢又烧钱，且可能覆盖用户预期，因此只给诊断建议芯片由用户决定。

### 3. 乐观锁防覆盖与失败降级
- **选择**：执行 `auto_fix_steps` 前锁住 `EditSession` 校验 `session.current_revision_id == plan.completed_revision_id`；若不相等则放弃写入，仅发 `verify` 建议消息。若 VLM 调用失败，置 `verify_status = "skipped"`。
- **理由**：用户可能在计划刚完成后的 1–2 秒内手动拖动图层或调色，绝不能让后台自检覆盖用户最新操作。

### 4. SSE `agent_message` 实时推送
- **选择**：复用现有 `session:{session_id}:events` Redis Pub/Sub 通道新增 `event_type: "agent_message"`，携带 `message` 与 `revision_updated` 标志。
- **理由**：无需新建 WebSocket 或轮询接口，前端 `useSSE` 收到后按需刷新 `["agent-messages", sessionId]` 与 `["session", sessionId]`。

## Risks / Trade-offs

- **[Risk] `started_revision_id` 与 `completed_revision_id` 之间若包含 `pending_confirm` 等待期，用户可能在确认前手动改过画布** → **Mitigation**：在 `PlanService.confirm_plan`（以及单步自动执行启动时）记录 `started_revision_id`，确保对比基准是计划真正开始执行前的版本。
- **[Risk] VLM 验收过于挑剔导致频繁触发 `minor_fix`** → **Mitigation**：Prompt 明确仅在存在明显缺陷（文字裁切/不可读、严重过曝/死黑、明显偏色）时才返回 `minor_fix`，轻微主观审美差异一律返回 `pass` 并可附带可选建议芯片。
- **[Risk] SSE 断线期间错过了 `agent_message` 事件** → **Mitigation**：`AgentMessage` 已持久化在 PostgreSQL，前端在 `useSSE.onOpen` 重连回调中同时 invalidate `["agent-messages", sessionId]` 即可自动补齐。
