## Context

当前 `AgentPictureFixer` 的规划入口（`POST /api/sessions/{session_id}/plans`）是无状态单轮模式：`planner.py` 仅构造 `[SystemMessage(canvas_context), HumanMessage(goal)]`，且只要模型未返回 `tool_calls` 就回退到 7 条关键词规则或抛出 `422`。同时 `build_canvas_context` 缺少图层 `transform` 与 `adjustments` 现值，后端也未暴露 `Revision` 列表与回滚接口。详见 `proposal.md`。

## Goals / Non-Goals

**Goals:**
- 建立会话级多轮对话持久化（`agent_messages`）与原子回合接口（`/agent/turns`），支持纯问答/澄清与 DAG 计划分流。
- 补全规划器上下文（图层坐标、非零调色现值、完整文字属性、活跃选区、最近 5 条 Revision 摘要、最近 10 条对话历史）。
- 提供 `GET /revisions`、`POST /revisions/{id}/revert` 与第 26 个工具 `revert_revision`，支持连续撤销不乒乓。
- 在 `execution_plans` 预留 `started_revision_id`、`completed_revision_id`、`verify_status`、`verify_round`，供后续 Verify 闭环复用。
- 保持现有 `POST /plans` 与 `backend/tests/eval/cases.json` 12 条离线评测基线 100% 兼容。

**Non-Goals:**
- 本阶段不向 LLM 发送画布图像像素（由 `add-vlm-canvas-observation` 负责）。
- 本阶段不实现执行后自动视觉验收（由 `add-agent-verify-loop` 负责）。
- 不新增左侧常驻聊天栏，保持 Apple HIG 全屏画布与底部灵动岛交互。

## Decisions

### 1. 新增 `agent_messages` 表而非复用 `execution_plans`
- **选择**：独立建表 `agent_messages`，通过可空外键 `plan_id` 与 `revision_id` 关联计划和版本。
- **理由**：纯问答/澄清回合没有 `dag_steps`，若强行写入 `execution_plans` 会污染 `StudioEditorPage` 的未完成计划恢复逻辑与 `PlanReviewCard` 状态机。
- **替代方案**：在 `execution_plans` 增加 `kind="chat"` 并允许空 `dag_steps` → 需修改所有查询 `ExecutionPlan` 的地方，耦合度高，放弃。

### 2. 原子回合落库顺序：先调 LLM，再同事务写库
- **选择**：在 `POST /agent/turns` 中先读取上下文并 `commit()` 释放数据库连接，调用规划模型后再开启新事务一次性写入 `user_message`、`ExecutionPlan`（如有）和 `assistant_message`。
- **理由**：遵循 `core-data-contract`“不在外部 LLM 调用期间持有数据库连接”的约束，同时避免网关超时或 `unsupported` 失败时在数据库留下孤立的 `user` 消息。

### 3. 显式 `PlannerOutcome` 四分支替代 `list | None`
- **选择**：`plan_with_llm` 返回 `PlannerOutcome(mode="plan" | "reply" | "unsupported" | "unavailable", steps=..., reply_text=...)`。
- **理由**：区分“模型正常回答/反问（`reply`）”与“网关故障/未配置（`unavailable`）”，避免咨询类问题误触发 `DETERMINISTIC_RULES`；同时保留 `unsupported` 语义，使 `/plans` 继续返回 `422 plan.instruction_unrecognized`。
- **实现方式**：在 `PLANNER_SYSTEM_PROMPT` 中约定：若请求超出图像编辑范围（如写诗、写简历），返回固定前缀或结构化标记（如 `[UNSUPPORTED]`），由解析器映射为 `mode="unsupported"`；若为修图咨询或澄清，直接返回自然语言文本映射为 `mode="reply"`。

### 4. 增量调色通过上下文现值 + Prompt 约束实现，不新增增量工具
- **选择**：在 `build_canvas_context` 注入非零 `adjustments` 现值，要求模型在现值上叠加增量并钳位到 `[-1.0, 1.0]`。
- **理由**：保持 `ToolSpec` 契约稳定，不破坏现有 `adjust_color` 评测用例与前端 WebGL2 管线。

### 5. 前进式回滚与防乒乓策略
- **选择**：`revert_revision` 与 `POST /revisions/{id}/revert` 均通过 `commit_revision` 追加新版本，并在 `Revision.action_summary` 使用统一前缀（如 `Reverted to revision #N`）。当 `revert_revision` 未指定 `target_revision_number` 时，沿 `parent_revision_id` 跳过已标记为回滚目标的节点，定位到前一个有效编辑版本。
- **理由**：保留完整不可变历史树，天然兼容 `useDocumentHistory` 的乐观并发同步，且连续说“撤销上一步”不会在两个版本间来回跳变。

## Risks / Trade-offs

- **[Risk] 规划模型在纯文本模式下误把咨询问题当成 `unsupported` 或强行调用工具** → **Mitigation**：在 `PLANNER_SYSTEM_PROMPT` 给出清晰的三分法示例（修图操作 → tool_calls；修图咨询/参数模糊 → 自然语言回复；非修图领域 → `[UNSUPPORTED]`），并在 `tests/eval/` 增加对应离线用例回归。
- **[Risk] `AgentBar` 展开后遮挡画布底部或与 `CandidateDrawer` / `SelectionToolbar` 重叠** → **Mitigation**：展开抽屉与 `CandidateDrawer`、`SelectionToolbar` 互斥显示（打开抽屉时自动收起候选抽屉），并限制最大高度 `min(360px, 45vh)`。
- **[Risk] `execution_plans` 新增字段影响现有测试构造** → **Mitigation**：新增列全部提供服务端默认值（`verify_status="none"`, `verify_round=0`, `started_revision_id=None`, `completed_revision_id=None`），保持向后兼容。

## Migration Plan

1. 执行 Alembic 迁移 `0009_agent_messages`（新建 `agent_messages` 表，为 `execution_plans` 添加 4 个可空/带默认值列）。
2. 回滚策略：执行 `alembic downgrade -1` 删除 `agent_messages` 表与新增列；现有 `/plans` 端点行为保持向后兼容。
