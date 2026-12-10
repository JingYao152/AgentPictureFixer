## 1. 执行追踪数据层

- [x] 1.1 在 `backend/app/providers/base.py` 定义 `ProviderAttempt` frozen dataclass（provider、model、ordinal、outcome、duration_ms、used），并给 `TaskResult` 增加默认空元组的 `attempts` 字段；验证 `cd backend && uv run pytest tests/test_providers.py tests/test_cloud_provider.py -q` 全绿且无构造点报错。
- [x] 1.2 在 `backend/app/providers/cloud_provider.py` 的 `run_task` 中记录每次尝试：超时、限流、失败、成功分别落 `outcome`，成功项标记 `used=true`，mock 回退保留真实失败原因；验证新增单测覆盖“首次超时后重试成功”和“全部失败回退 mock”两条路径，`uv run pytest tests/test_cloud_provider.py -q` 通过。
- [x] 1.3 在 `backend/app/worker/worker.py` 的 `_provenance` 与运行收尾处写入 `result_data["trace"]`：step_id、tool_name、started_at、finished_at、duration_ms、cost、source、fallback_reason、attempts；单 run 最多 8 条 attempt，超出写 `attempts_truncated`；验证扩展 `tests/test_worker.py` 断言 trace 字段存在且重试成本被累加。
- [x] 1.4 在计划执行路径记录同步步骤的起止时间并聚合出计划级耗时；验证 `cd backend && uv run pytest tests/test_plan_engine.py tests/test_plan_engine_failure.py -q` 通过，且断言含同步步骤的计划也有 duration。

## 2. Trace 查询 API

- [x] 2.1 新增 `backend/app/schemas/execution_trace.py`：`ProviderAttemptView`、`StepTraceView`、`ExecutionTraceResponse`（含 `recorded: bool` 以兼容旧数据）；验证 `uv run pyright` 无错误。
- [x] 2.2 新增 `backend/app/services/execution_trace_svc.py`：按 run 与按 plan 读取 `result_data.trace` 并聚合，缺失 trace 时返回 `recorded=false` 而不抛错；验证新增单测覆盖“有 trace / 无 trace / 部分步骤缺失”三种输入。
- [x] 2.3 新增 `backend/app/api/execution_trace.py`，提供 `GET /sessions/{session_id}/runs/{run_id}/trace` 与 `GET /sessions/{session_id}/plans/{plan_id}/trace`，复用会话与计划归属校验，跨用户返回 404；在 `app/main.py` 注册路由；验证 `uv run pytest tests/test_export.py tests/test_plans.py -q` 不受影响并新增两个 404 用例。
- [x] 2.4 运行 `just gen-api` 同步 `frontend/src/api/generated/`；验证 `cd frontend && pnpm typecheck` 通过且新类型可被引用。

## 3. 前端执行详情

- [x] 3.1 在 `frontend/src/features/agent-bar/PlanReviewCard.tsx` 增加“执行详情”展开项，展开时用 TanStack Query 请求 trace，不阻塞画布；验证 `cd frontend && pnpm test -- PlanReviewCard` 通过。
- [x] 3.2 展示每个异步步骤的 provider、尝试序号、耗时、来源与失败原因；`recorded=false` 时显示“无明细”而不是报错；验证组件测试覆盖有trace、无trace、失败步骤三种状态。
- [x] 3.3 补充 `frontend/src/features/agent-bar/__tests__/PlanReviewCard.test.tsx` 的交互断言；验证 `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test` 全绿。

## 4. Agent 行为评测

- [x] 4.1 新增 `backend/tests/eval/`：定义 `EvalCase`、`ExpectedBehavior` Pydantic 模型与加载器，缺 required category 时拒绝加载；验证新增单测覆盖缺失类别与非法参数约束两种失败。
- [x] 4.2 编写至少 12 条用例，覆盖单步、多步、目标图层歧义、不支持指令、需确认、异步失败重试六类；每条声明期望工具序列、参数约束、确认策略与终态；验证 `cd backend && uv run pytest tests/eval -q` 收集到全部用例。
- [x] 4.3 实现评测 runner：注入夹具规划函数 → `assemble_steps` → `validate_dag_plan` → 确认策略与终态断言；夹具缺失时判失败且不调用真实模型；验证单测覆盖“工具选错”“参数越界”“缺夹具”三种失败。
- [x] 4.4 输出 `artifacts/eval/latest.json` 与 `artifacts/eval/latest.md`，包含用例版本、通过/失败数、失败用例的期望与实际差异；验证一次完整运行生成两个文件且 Markdown 含失败明细。
- [x] 4.5 将评测接入 pytest（`tests/eval/test_agent_behavior.py`），任一用例失败时测试失败；验证 `cd backend && uv run pytest -q` 全绿。

## 5. 验证与演示入口

- [x] 5.1 在 `Justfile` 增加 `eval`、`verify`、`smoke`：`verify` 依次执行 `check-backend`→`check-frontend`→`test-backend`→`test-frontend`→`eval`，任一步失败即退出非零；验证故意破坏一个测试时 `just verify` 返回非零并指出阶段。
- [x] 5.2 恢复后运行 `just verify` 全绿；验证输出包含每个阶段的名称与结果。
- [x] 5.3 在已启动的本地栈上运行 `just smoke`（复用 `tests/e2e/test_mock_pipeline.py` 路径，mock 模式），验证无需真实模型凭据即可完成会话创建、生成与导出，并打印会话 ID 与导出结果。

## 6. 面试材料

- [x] 6.1 新增 `docs/interview/index.md` 与 10 篇技术点文档（认证、Provider 抽象、异步队列与 SSE、画布与图层、规划模型与图编排、统一工具注册表、区域选择、图层拆分、多步计划与人工确认、部署）；每篇按“问题→方案→代码位置→取舍”组织；验证每篇至少链接 1 个实现文件与 1 个测试文件，且链接路径真实存在。
- [x] 6.2 新增 `docs/interview/qa.md`，覆盖规划策略取舍、工具调用可靠性、失败恢复、并发与幂等、成本控制、评测方法、同步与异步边界；每题说明本项目做法与被否定的备选；验证每题至少引用 1 个文件路径。
- [x] 6.3 校对材料：所有定量声明标注来源（测试输出、评测报告或 trace）；部署篇明确标注为“已有提案、尚未完成”；验证 `rg -n 'TODO|待补|约[0-9]' docs/interview` 无未处理项。
