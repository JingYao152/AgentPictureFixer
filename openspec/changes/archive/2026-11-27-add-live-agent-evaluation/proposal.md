## Why

现有 Agent 行为评测（`backend/tests/eval/`，27 条用例）是纯 fixture 回放：`fixture_planner()` 直接把录好的 tool_calls 交给计划管线，从不调用真实 planner 模型。因此 planner prompt、工具 schema 或 `PLANNER_MODEL` 发生变化时，离线评测依然全绿，无法回答"换模型后这些指令还选得对工具吗"。本项目的 planner 模型是可配置的（`app/core/config.py:111-114`）；真实模型决策层的质量目前没有任何可复现的度量。

## What Changes

- **新增 live 评测通道**：对真实 `plan_with_llm()` 与 `clarify_instruction()` 执行现有用例中**单次规划即可判定**的部分（plan / reply / unsupported / clarify 四类，共 22 条）。5 条 `scripted_responses` ReAct 用例验证的是代码护栏（迭代上限、重复动作拦截、异步交接），不是模型行为，保留在离线套件，不进入 live 通道。
- **生产路径可注入**：给 `plan_with_llm()` 增加可选 `model` 参数（与 `run_react_loop(model=...)`、`clarify_instruction(model=...)` 一致），live 通道注入一个已经 `bind_tools()`、`max_retries=0`、带超时与调用计数的模型包装；生产默认行为不变。
- **live 报告与基线**：独立产物 `artifacts/eval/live-latest.{json,md}`，输出通过率（skipped 不计入分母）、工具选择准确率、参数断言通过数、调用次数、逐次调用的延迟 p50/p95、模型标识；与 `baseline.json` 比较，`REQUIRED_CATEGORIES` 内的基通过→现失败即非零退出。基线缺失时只报告不阻断；模型不匹配时失败，除非显式更新基线。
- **预算与失败语义**：`EVAL_MAX_INVOCATIONS` 默认 120，按模型 invoke 计数；超限立即终止整轮。模型超时、异常、`unavailable`、clarify 确定性 fallback 一律判用例失败，不允许"无工具调用即通过"。
- **离线彻底断网**：修复离线 CLI 路径中 clarify 用例可能构造真实模型的问题（强制确定性 fallback），并在 offline/live 切换时清理 `get_planner` 与 `get_clarification_model` 缓存。
- **新增 Justfile 入口**：`just eval-live`、`just eval-baseline`；`just eval` 与 `just verify` 保持零网络、零成本不变。
- **非目标**：不做 fixture 自动重录（live 结果不写回用例文件）、不做 ReAct 的 live 评测、不做多模型 A/B 对比、不改图像视觉质量指标、不改 REST/SSE/MCP 契约。

## Capabilities

### New Capabilities

- `live-agent-evaluation`: 以真实 planner 模型执行单次规划类行为用例，输出与基线可比较的通过率、工具准确率、延迟与调用预算报告。

### Modified Capabilities

无。既有 `agent-behavior-evaluation` 的离线 fixture 回放契约保持不变；本变更只新增 live 通道并加固离线通道的断网保证。

## Impact

- 代码：`backend/tests/eval/`（新增 live runner、指标、基线）、`backend/app/agent/planner.py`（`plan_with_llm` 可选 `model` 参数）、`Justfile`、`docs/live-agent-evaluation.md`。
- 测试：新增离线单测覆盖 live 适配器、预算、指标与基线；`just verify` 仍只跑离线套件。
- 外部调用：仅在显式启用 live 模式时调用已配置的 planner 端点；报告与日志不得包含凭据。
- 契约：对 API、工具、`LayerDocument` 无影响。
