## Context

离线评测（`backend/tests/eval/`）已有可复用的用例模型、执行器、双格式报告与 CLI，27 条用例覆盖 11 个类别。核对其真实结构后，以下事实决定了本设计：

- `plan_with_llm(goal, canvas_context, history=None, *, observation=None)` 无模型注入点，内部直接 `get_planner()`（`planner.py:476`），后者带 `@lru_cache`（`:333`）。生产 `get_planner()` 返回 `model.bind_tools(build_tool_schemas())`（`:343-349`），`plan_with_llm` 依赖 `message.tool_calls`（`:559`）——未绑定的模型不会产出 tool_calls。
- 其内部 follow-up 循环最多 8 次 `invoke`（`_MAX_PLAN_STEPS = 8`，`planner.py:77, 534`），产生工具后会追加 `_FOLLOW_UP` 再调用一次，因此**任何产生工具调用的 plan 用例至少 2 次 invoke**。
- `plan_with_llm` 的 `planner.invoke` 被 `except Exception` 包住并降级为 `mode="unavailable"`（`:535-556`）；`clarify_instruction` 同样捕获 `Exception` 并转 deterministic fallback（`mode_router.py:540-547`）。
- `run_case()` 的 clarify 分支只接受 `reply_fixture` 字符串并包成 `RunnableLambda`（`runner.py:302-312`）；唯一的 clarify 用例没有 `reply_fixture`，实际落到 `get_clarification_model()` 或确定性 fallback（`mode_router.py:529-531`）。reply 分支检查的是 `case.reply_fixture` 非空而非模型实际输出（`:345-348`）；`PlannerCallable` 返回 `list | None`，丢失 `PlannerOutcome.mode`（`:27`）。
- `get_clarification_model()` 构造 `ChatOpenAI` 时不传 `max_retries`/`timeout`，且带 `lru_cache`（`mode_router.py:444-459`）。
- 8 条模式用例中 5 条是 `scripted_responses`，其中 `react-guardrail-max-iterations` 期望模型连续 6 次同一工具、`react-iterative-brighten` 期望精确参数序列——真实模型不会复现，这类用例测的是代码护栏。
- `tests/conftest.py:33-45` 的断网只在 pytest 进程内成立；非 pytest 入口下 `settings.planner_enabled` 默认 True。
- `write_reports` 固定写 `artifacts/eval/latest.{json,md}`（`report.py:167-168`）；`CaseResult`（`runner.py:477-514`）只有 `passed: bool`，不含 status、调用次数、延迟。

约束：`just verify` 必须零网络；模型非确定性；planner 端点可能挂起。

## Goals / Non-Goals

**Goals:**
- 用同一套断言逻辑评估真实模型，且失败能区分"模型行为错"与"基础设施不可用"。
- 预算能真正终止整轮，不被生产路径的异常兜底吞掉。
- 指标定义精确到可写成单测。

**Non-Goals:**
- 不做 fixture 自动重录（live 结果不写回用例文件；重录由人按需手工完成）。
- 不做 ReAct 的 live 评估（护栏类用例离线即可）。
- 不做多模型对比、不做自动选模型。
- 不改 REST/SSE/MCP、不改 `LayerDocument` 或 `ToolSpec`。

## Decisions

### 1. 为 `plan_with_llm` 增加可选 `model` 参数（唯一的生产代码改动）

**Decision**: `plan_with_llm(..., *, observation=None, model: Runnable | None = None)`，内部 `planner = model if model is not None else get_planner()`。

**Rationale**: 计数必须发生在每次 `invoke` 上，而 invoke 在 `plan_with_llm` 内部循环里。外部包装 `get_planner()`（monkeypatch + `cache_clear`）能实现但脆弱且对并发不安全；在调用层计数则无法覆盖循环内的 follow-up 调用。加可选参数与 `run_react_loop(model=...)`、`clarify_instruction(model=...)` 的既有模式一致，默认行为不变。

**Alternative**: monkeypatch `app.agent.planner.get_planner`。否决：跨用例泄漏风险高。

### 2. live 模型 = `bind_tools()` → 超时/无重试 → 计数包装

**Decision**: live plan 模型按以下顺序构造：先以 `ChatOpenAI(model=..., base_url=..., api_key=..., temperature=0, max_retries=0, timeout=<EVAL_TIMEOUT_SECONDS 默认 60>)` 构造，再 `bind_tools(build_tool_schemas())`，最后包一层计数包装器（记录每次 invoke 的延迟与累计次数）。clarify 模型同样参数构造但**不绑定工具**，也走同一个计数包装器，不使用 `get_clarification_model()`。

**Rationale**: 报告指出两个问题：未绑定工具的模型不会产出 tool_calls，16 条 plan 用例会全退化为 reply；`get_clarification_model()` 不传 `max_retries`/`timeout` 且带缓存，可能返回默认配置实例，违反"一次计数=至多一次请求"。

**Alternative**: 复用 `get_planner()` 再包装。否决：无法关闭 SDK 重试，且 `lru_cache` 会把 live 配置泄漏到生产调用。

### 3. 预算用 `BaseException` 子类实现，穿透生产路径的 `except Exception`

**Decision**: `BudgetExceeded(BaseException)`。计数包装器在超出 `EVAL_MAX_INVOCATIONS` 时抛出；`plan_with_llm` 与 `clarify_instruction` 的 `except Exception` 不会捕获它，异常直达 live runner，runner 捕获后终止整轮并输出 budget-exceeded 报告。

**Rationale**: 报告第 2 条：若继承 `Exception`，异常会被 `planner.py:535-556` 与 `mode_router.py:540-547` 吞掉，用例退化为 unavailable/fallback，整轮继续，spec 的"stop and fail"落空。`BaseException` 子类与 `KeyboardInterrupt` 同类，只由 runner 显式捕获。

**Alternative**: 包装器记录标志位、runner 每次调用后检查。否决：`plan_with_llm` 内部循环可能连续多次 invoke，标志位检查只能发生在整次调用返回后，超出的那次调用已经发生。

### 4. live 适配器返回结构化结果，而不是沿用 `list | None`

**Decision**: 新增 `tests/eval/live.py` 定义 `LiveOutcome`（`mode: plan|reply|unsupported|unavailable|clarify|fallback`、`steps`、`reply_text`、`suggestions: list[str]`、`used_fallback`、`latencies_ms: list[float]`、`invocations: int`）。`run_case()` 增加可选 `live: LiveOutcome | None = None`：提供时 plan 分支使用 `live.steps` 并跳过 `case.fixture is None` 前置失败；reply/unsupported 分支断言 `live.mode` 与 `live.reply_text.strip()` 非空；clarify 分支断言 `live.used_fallback is False` 且解析出 0–3 条选项。

**Rationale**: 现有 `PlannerCallable` 的 `list | None` 把语义压平，导致 unavailable 被当作"无工具调用"通过、reply 检查录制文本。`LiveOutcome` 显式承载语义，断言才有意义。逐次延迟放在 `latencies_ms` 而非单个标量，因为一条 plan 用例至少 2 次 invoke。

### 5. 范围限定为 22 条单次规划类用例，ReAct 以 skipped 上报

**Decision**: live 只执行 `mode ∈ {plan, reply, unsupported, clarify}` 的 22 条。5 条 `scripted_responses` 在报告中以 `status="skipped"`、`skipped_reason="offline-guardrail"` 呈现，**不计入通过率分母**。为此 `CaseResult` 增加 `status: passed|failed|skipped` 与 `skipped_reason`。

**Rationale**: `react-guardrail-max-iterations`（期望连续 6 次同一工具）与 `react-iterative-brighten`（期望精确 exposure 0.2→0.35）按构造不会被真实模型复现，强行 live 只会产生稳定的假失败。skipped 必须是一等状态，否则"上报 skipped"与"通过率分母"都无法表达。

### 6. 不做 fixture 自动录制；陈旧检测只覆盖 `recording` 已存在的用例

**Decision**: 本变更**不实现** live 结果回写用例文件，也**不修改 `EvalCase` schema**。若需要更新 fixture，由人重新运行 live 后手工修改，或后续另立变更。`recording`/`inputs_sha256` 等录制机制留给后续变更设计。

**Rationale**: 审查指出两组互锁：录制范围（只录通过项）与"27 条全部带 recording"冲突；5 条 react 永远无法 live 录制，"全部带 recording"必然失败，离线门禁被锁死。把录制移出本变更范围后，这些矛盾整体消失，而且 live 的核心价值（度量真实模型）不需要写回能力。

**Alternative**: 保留录制并把不变量限定为 22 条。否决：仍然存在"失败的 live 用例无法录制 → 永远缺 recording → 门禁失败"的循环，且格式保持写入显著增加实现量与风险。

### 7. 基线以 per-case 通过状态为内容；缺失放行、模型不匹配失败

**Decision**: `tests/eval/baseline.json` 记录 `{model, recorded_at, cases: {case_id: status}}`。运行规则：
- 无 baseline 文件 → 只报告，标记 `baseline: none`，退出码 0。
- `baseline.model != run.model` 且未传 `--update-baseline` → 整轮失败。
- 回归 = 基线中 `passed` 且当前 `failed`，且 `category ∈ REQUIRED_CATEGORIES`（复用 `models.py:27-36`）。不在其中的只报告不阻断。
- skipped 用例不参与回归判定。

`just eval-baseline` 从**最近一次运行导出的结果文件**生成 baseline，不重跑模型，避免"人工 triage 的结果"与"自动重跑的结果"不一致。

**Rationale**: 报告第 6 条指出首次无 baseline 的行为未定义、`eval-baseline` 语义不明。

### 8. live 报告独立路径，指标在 runner 侧采集

**Decision**: live 写 `artifacts/eval/live-latest.{json,md}`，离线继续写 `latest.{json,md}`。`CaseResult` 增加 `status`、`skipped_reason`、`invocations`、`latencies_ms: list[float]`、`param_assertions_passed`、`param_assertions_total`；`run_eval_set` 汇总 `tool_accuracy`（执行的 plan 用例中工具序列匹配的比例）与 p50/p95（对全部 invocation 延迟合并取分位）。case 级延迟以 `sum(latencies_ms)` 记录，报告中同时给出 case 级 p50/p95。

**Rationale**: 报告第 5、7、8 条指出标量延迟无法支持逐次分位、skipped 无承载字段、report.py 单独扩展拿不到数据。

### 9. 离线严格断网，并清理两个模型缓存

**Decision**: `run_case()` 的 clarify 分支在非 live 下显式使用 `_deterministic_clarification()`，不调用 `get_clarification_model()`；offline/live 切换时同时 `get_planner.cache_clear()` 与 `get_clarification_model.cache_clear()`。

**Rationale**: 非 pytest 入口下离线 CLI 会构造真实模型，这是既有缺陷；本变更引入 live 后它会变成核心边界。

### 10. 单一入口：CLI 为主，环境变量为默认值

**Decision**: 主入口 `python -m tests.eval`，新增 `--mode offline|live`、`--max-invocations`、`--baseline`、`--update-baseline`、`--from-report`、`--report-dir`。`--update-baseline` 记录当前运行结果；`--from-report` 只读已保存报告、不调用模型。live CLI 在任何模型构造前给 root handlers 安装日志脱敏过滤器。`EVAL_MODE`、`EVAL_MAX_INVOCATIONS`、`EVAL_TIMEOUT_SECONDS` 提供默认值，CLI 覆盖。不新增 pytest live 入口。`run_case()` 的 `planner` 参数在 live 下传 `fixture_planner(case)` 占位（live 分支不读取它）。

**Rationale**: 避免两套开关与两个入口并存；`run_case` 签名保持向后兼容。

## Risks / Trade-offs

- [真实模型非确定性导致同类用例抖动] → 基线只对比 `REQUIRED_CATEGORIES` 内的用例；抖动用例由人工 triage 后 `--update-baseline`，不做自动重试。
- [planner 端点挂起导致整轮长时间阻塞] → 模型 `timeout=60s`、`max_retries=0`；启动前一次探测（计入预算），失败整轮 skip 并以退出码 2 结束。
- [不再有自动录制，fixture 可能长期落后于 prompt/schema] → 明确记录为已知缺口；后续变更若引入自动录制，可直接复用本变更的 live 通道。
- [`BudgetExceeded(BaseException)` 可能被 pytest 之外的框架特殊处理] → 仅在 live CLI 路径捕获；单测覆盖"异常穿透 `except Exception`"这一具体行为。
- [给 `plan_with_llm` 加参数改变生产签名] → 参数可选且默认路径不变；单测覆盖未传 `model` 时行为不变。

## Migration Plan

1. 合入后 `just verify` 行为不变（只跑离线）。
2. 运行一次 `just eval-live`（无 baseline，只报告）。
3. 人工 triage 报告后运行 `just eval-baseline` 由最近结果生成基线并提交。
4. 回滚：删除 live 入口与 baseline 即可；`plan_with_llm` 的可选参数可保留。
