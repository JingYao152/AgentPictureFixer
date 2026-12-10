## Context

当前实现已经提供计划、工具运行和 Provider 结果的骨架，但缺少可查询的执行证据：

- `ToolRun` 已保存 `status`、`created_at`、`started_at`、`finished_at`、`error_code`、`result_data`，足以计算单次运行的耗时与终态。
- `TaskResult` 只有最终结果：`source`、`fallback_reason`、`cost`，没有“第几次尝试、每次多久、每次为什么失败”。
- `CloudAPIProvider.run_task` 是所有真实 Provider 路由的唯一入口；`SYNC_DOCUMENT` 步骤不经过 Provider。
- 前端 `PlanReviewCard` 只显示步骤状态，没有耗时、来源与失败明细。
- 测试覆盖广（35 个计划／导出相关用例已通过），但 Agent 的“行为正确性”没有固定指令集，改动 planner 只能靠手点。
- `Justfile` 已有 `check`、`test-backend`、`test-e2e`，但没有一个聚合门禁；`tests/e2e/test_mock_pipeline.py` 已提供无真实模型的端到端路径，但要求本地栈运行。

这些约束决定了本变更以“复用现有结构、只加观测与评测”为主，不重建计划引擎。

## Goals / Non-Goals

**Goals:**

- 一次计划执行结束后，能从 API 与编辑器回答：哪些步骤执行了、每步多久、调了哪个 Provider、重试了几次、为什么失败、累计成本多少。
- 修改 planner 或工具参数后，能在离线环境用固定指令集判断是否回归。
- 面试现场用一条命令证明代码健康，用一条命令跑通 mock 全链路。

**Non-Goals:**

- 不引入 OpenTelemetry、Prometheus、日志聚合或 APM；trace 只服务本项目的查询与展示。
- 不评估生成图片的美观度、真实模型准确率或用户满意度。
- 不做分布式追踪、跨服务 trace 传播与采样。
- 不改动 `LayerDocument`、25 个 `ToolSpec` 的参数语义或现有 API 的既有字段含义。
- 不做 Docker 交付；由既有 `2026-11-10-containerized-deployment` 负责。

## Decisions

### D1. Trace 存放在 `ToolRun.result_data`，不新建事件表

`result_data` 是 JSONB，已经在写入 Provider 来源、成本与生成资产 ID。新增结构：

```text
result_data.trace = {
  "step_id": "step_2",
  "tool_name": "remove_background",
  "started_at": "...",
  "finished_at": "...",
  "duration_ms": 1830,
  "attempts": [
    {"provider": "fal", "model": "birefnet/v2", "ordinal": 1,
     "outcome": "timeout", "duration_ms": 60000},
    {"provider": "fal", "model": "birefnet/v2", "ordinal": 2,
     "outcome": "succeeded", "duration_ms": 1830, "used": true}
  ],
  "cost": 0.08,
  "source": "cloud:fal/birefnet-v2",
  "fallback_reason": null
}
```

理由：写入点已经在 worker 内，事务边界与 revision 提交一致；不需要新增表与迁移；现有 SSE 的 `tool_run` 事件可以携带同一结构。

备选：独立 `provider_attempts` 表。查询更灵活，但每次调用多一次写入、需要迁移与级联清理，对应届项目的收益不足。OpenTelemetry 的面试价值高，但会把交付面扩大到 collector 与后端存储，与本变更“可演示”的目标冲突。

限制：单个 run 最多保留 8 条 attempt；超出截断并写 `attempts_truncated: true`。plan 级 trace 由步骤 trace 聚合，不重复存储 Provider 明细。

### D2. 在 `CloudAPIProvider.run_task` 采集 attempt，`TaskResult` 增加可选字段

`TaskResult` 是 frozen dataclass。新增 `attempts: tuple[ProviderAttempt, ...] = ()`，默认空元组，现有构造点与测试不受影响。`ProviderAttempt` 也是 frozen dataclass，字段为 provider、model、ordinal、outcome、duration_ms、used。

理由：`run_task` 已经持有 adapter、retry 循环、超时与 fallback 判断，是唯一能同时拿到“第几次、哪个 provider、什么错误”的位置。adapter 内部只能看到自己，无法知道路由顺序。

备选：在各 adapter 内记录。会复制同样的逻辑到多个协议实现，且拿不到“是否最终被采用”。用日志解析。不可查询，且面试演示时需要额外工具。

### D3. 只读 trace 接口挂在会话下，复用现有鉴权

新增两个只读端点：

- `GET /api/sessions/{session_id}/runs/{run_id}/trace`
- `GET /api/sessions/{session_id}/plans/{plan_id}/trace`

两者都通过 `get_owned_session` / `_get_owned_plan` 的等价校验；跨用户一律返回 404，与现有资源行为一致。

理由：trace 的生命周期属于会话；复用现有依赖可以避免一套新的授权逻辑。

备选：把 trace 并入 `GET /sessions/{id}`。会让会话详情随 trace 增长而变大，编辑器轮询时产生无谓传输。独立顶层 `/traces/{id}`。会绕开会话授权链，需要重复实现归属校验。

### D4. 前端按需请求 trace，不进入实时事件流

`PlanReviewCard` 增加“执行详情”展开项；展开时才用 TanStack Query 请求 trace。运行中的步骤显示当前状态，结束后显示耗时与 attempt 明细。

理由：现有 `plan_updated` 事件已经覆盖状态变化；把完整 attempt 明细放进每条 SSE 会放大消息体积，而用户只在排查时需要。

备选：在 SSE 中增量推送 trace。需要事件序列化、重放与前端合并，复杂度高于收益。

### D5. 评测把“模型调用”收敛为可注入函数

评测用例的输入是中文指令与画布摘要，输出是规划器返回的步骤列表。生产路径仍调用 `plan_with_llm`；评测路径注入一个从夹具读取响应的函数，然后走同一套 `assemble_steps` → `validate_dag_plan` → 确认策略判定。

夹具格式：

```json
{
  "case_id": "multi-step-remove-and-warm",
  "instruction": "去掉背景，再把整体调暖一点",
  "canvas_context": "canvas 1080x1080; 1 layers ...",
  "response": [
    {"tool": "remove_background", "params": {}},
    {"tool": "adjust_color", "params": {"layer_id": "active_layer", "temperature": 0.35}}
  ],
  "expected": {
    "tools": ["remove_background", "adjust_color"],
    "ordered": true,
    "require_confirmation": true,
    "terminal_status": "pending_confirm"
  }
}
```

理由：`plan_with_llm` 的返回是一个普通的 `list[dict] | None`，注入点清晰；这样评测不依赖 langchain 内部结构，也不需要网络。

备选：monkeypatch `get_planner` 返回假的 ChatModel。会把测试绑定到 langchain 的消息协议，升级时容易碎。只测 `decompose_prompt_to_steps`。只覆盖关键词回退，无法验证 LLM 路径与多步确认。

夹具必须记录录制时的模型名与日期；评测报告明确“这是行为回归基线，不是线上准确率”。

### D6. 评测报告同时产出 JSON 与 Markdown

`just eval` 输出到 `artifacts/eval/latest.json` 与 `artifacts/eval/latest.md`，并在 stdout 打印失败用例。JSON 供后续工具消费，Markdown 供面试展示与人工复核。

理由：单测只能给出“通过／失败”，面试需要看到“期望工具序列 vs 实际工具序列”的差异。

备选：只打印到终端。无法留档，也无法在简历材料中引用。

### D7. 一键验证复用 Justfile，不引入新的任务运行器

`just verify` 依次执行：`check-backend` → `check-frontend` → `test-backend` → `test-frontend` → `eval`。任一步失败即停止并返回非零。`just smoke` 复用现有 `E2E=1` 路径运行 mock 管线，要求本地 Postgres/Redis/API 已启动。

理由：项目已经用 Justfile 作为统一入口，新增聚合目标成本最低，也便于面试现场解释。

备选：新增 Makefile 或 npm scripts。会形成第二套入口，增加维护面。

### D8. 面试材料以“证据卡”组织

`docs/interview/` 结构：

- `index.md`：10 个技术点索引与一句话结论
- `01-auth.md` … `10-deployment.md`：每篇统一四段——问题、方案、代码位置、取舍
- `qa.md`：高频追问与回答，每题给出“本项目怎么做／为什么不选另一条路”

每个技术点必须链接到至少一个实现文件与一个测试文件。部署篇标注为“已有提案、尚未完成”，不写成已实现。

理由：面试官追问的是“你为什么这么做”，不是“你用了什么”。统一四段结构能让回答保持在同一深度。

备选：一份长文档。难以按问题定位，也不方便逐篇更新。

## Risks / Trade-offs

- **Trace 撑大 `result_data`** → 单 run 最多 8 条 attempt，只存摘要字段，不存请求体与响应体。
- **评测夹具与真实模型行为漂移** → 夹具记录模型名与日期；报告只声称“确定性行为回归”，不声称线上准确率；真实模型抽查仍由 `REAL_PROVIDER_SMOKE=1` 的 live 测试承担。
- **`just verify` 变慢** → 评测离线运行，秒级；各阶段独立输出，失败时能立刻看出卡在哪。
- **文档与代码漂移** → 每个结论链接到文件与测试；后续可用脚本校验链接存在。
- **`just smoke` 依赖本地栈** → 文档写明前置条件；容器化变更完成后可缩减为一条 compose 命令。
- **attempt 记录影响热路径** → 只追加内存中的小对象，随结果一次性写入，不增加额外 I/O。

## Migration Plan

- `TaskResult.attempts` 与 `result_data.trace` 都是可选字段，旧数据读取时返回“未记录”，前端展示降级为“无明细”。
- 若后续需要按 trace 查询，再评估是否给 `tool_runs` 增加表达式索引；本变更不新增迁移。
- 回滚：移除 trace 写入与端点即可，不影响既有计划与运行记录。

## Open Questions

- trace 是否需要在 SSE 中实时增量推送，取决于后续是否做“运行中诊断”页面；当前按需查询已覆盖演示场景。
