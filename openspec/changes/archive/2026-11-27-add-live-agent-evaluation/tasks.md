## 1. 生产路径注入与 live 模型构造

- [x] 1.1 给 `backend/app/agent/planner.py::plan_with_llm()` 增加可选关键字参数 `model: Runnable[LanguageModelInput, AIMessage] | None = None`，内部改为 `planner = model if model is not None else get_planner()`；验证：`uv run pytest tests/test_planner.py -q` 通过，新增单测断言不传 `model` 时行为与改动前一致、传 `model` 时使用注入对象
- [x] 1.2 在 `backend/tests/eval/live.py` 实现 `build_live_plan_model()`：以 `ChatOpenAI(max_retries=0, timeout=EVAL_TIMEOUT_SECONDS)` 构造后 `bind_tools(build_tool_schemas())`，再包计数/延迟包装器；验证：单测断言包装后的模型带工具绑定（假 runnable 可返回 tool_calls 且被 `plan_with_llm` 解析为 steps），并断言 `invocations` 与 `latencies_ms` 长度一致
- [x] 1.3 实现 `build_live_clarify_model()`：同样参数构造但不绑定工具；验证：单测断言未调用 `bind_tools`，且构造参数含 `max_retries=0` 与显式 timeout
- [x] 1.4 实现 `LivePlanner` / `LiveClarify`：分别注入 `plan_with_llm(model=...)` 与 `clarify_instruction(model=...)`，把结果映射为 `LiveOutcome`（含 `mode`、`steps`、`reply_text`、`suggestions`、`used_fallback`、`latencies_ms`、`invocations`）；验证：单测用假 runnable 覆盖 `plan`/`reply`/`unsupported`/`unavailable`/`fallback` 五种映射

## 2. 预算终止

- [x] 2.1 新增 `BudgetExceeded(BaseException)`，计数包装器在超出 `EVAL_MAX_INVOCATIONS`（默认 120）时抛出；验证：单测把上限设为 2，断言第三次 invoke 抛出，且异常类型不是 `Exception` 的子类
- [x] 2.2 验证异常能穿透生产路径的兜底：单测让注入模型第三次调用抛 `BudgetExceeded`，断言 `plan_with_llm` 未把它转成 `mode="unavailable"`、`clarify_instruction` 未把它转成 fallback；验证：两条单测分别断言异常原样抛出
- [x] 2.3 live runner 捕获 `BudgetExceeded` 后终止整轮，输出 budget-exceeded 报告（已用/上限）并以非零退出；验证：单测构造低预算运行，断言后续用例未执行、报告字段正确

## 3. 断言路径与范围

- [x] 3.1 `CaseResult` 增加 `status: passed|failed|skipped` 与 `skipped_reason`；`run_case()` 增加可选参数 `live: LiveOutcome | None = None`：plan 分支使用 `live.steps` 且跳过 `fixture is None` 前置失败，reply/unsupported 断言 `live.mode` 与 `live.reply_text.strip()` 非空，clarify 断言 `used_fallback is False` 且选项数在 0–3；验证：新增单测覆盖 unavailable、reply 模式错、clarify fallback、空回复四种失败
- [x] 3.2 live 选择器跳过全部 `scripted_responses` 用例，标记 `status="skipped"`、`skipped_reason="offline-guardrail"`，不计入通过率分母；验证：单测断言 5 条被跳过、22 条进入执行，通过率分母为 22
- [x] 3.3 离线 clarify 路径改为显式使用 `_deterministic_clarification()`，不再调用 `get_clarification_model()`；验证：单测在 `planner_enabled=True` 时运行离线 clarify 用例，断言未构造 `ChatOpenAI`
- [x] 3.4 新增 fixture 在 offline/live 切换时同时清理 `get_planner` 与 `get_clarification_model` 的 `lru_cache`；验证：单测先构造 live 模型再跑离线用例，断言未复用 live 缓存实例

## 4. 指标与报告

- [x] 4.1 `CaseResult` 增加 `invocations`、`latencies_ms: list[float]`、`param_assertions_passed`、`param_assertions_total`；`run_eval_set` 汇总 `tool_accuracy`（执行过的 plan 用例中工具序列匹配比例）与 p50/p95（合并全部 invocation 延迟取分位）；验证：单测用构造结果集断言 accuracy 与分位数正确，且 case 级延迟等于其 `latencies_ms` 之和
- [x] 4.2 报告写入支持 `--report-dir`：live 写 `artifacts/eval/live-latest.{json,md}`，离线继续写 `latest.{json,md}`；报告含 `mode`、`model`、`baseline: none|compared` 字段，skipped 用例单列；验证：先跑离线再跑 live（假模型），断言离线报告逐字节未变、live 报告含 skipped 列表
- [x] 4.3 report 写入前做凭据模式检查（`sk-`、`nvapi`、`Authorization`、`api_key`），命中即拒绝写盘并指出字段；验证：单测注入含假 key 的报告载荷，断言写盘被拒绝且目标文件未创建

## 5. 启动探测与基线

- [x] 5.1 live 启动前做一次端点探测（一次最小 invoke，计入预算）；失败则整轮 skip、打印原因、退出码 `2`；验证：用错误 `base_url` 运行 CLI，断言退出码 2、无 live 报告生成
- [x] 5.2 新增 `backend/tests/eval/baseline.py`：读取/写入 `baseline.json`（`{model, recorded_at, categories, cases}`）；`regressions()` 只对 `REQUIRED_CATEGORIES`（复用 `models.py`）内的"基通过→现失败"计为回归，skipped 不参与；验证：单测覆盖回归、非必需类别不阻断、skipped 忽略三种情况
- [x] 5.3 baseline 比较规则：文件缺失→只报告并标记 `baseline: none`、退出码 0；`baseline.model != run.model` 且未传 `--update-baseline`→整轮失败；验证：三条单测分别覆盖
- [x] 5.4 `--from-report` 从最近一次运行导出的结果文件生成基线，不重新调用模型；验证：单测断言生成过程无模型调用（用计数包装器断言 invocations 为 0）

## 6. CLI 与 Justfile

- [x] 6.1 `backend/tests/eval/__main__.py` 增加 `--mode offline|live`、`--max-invocations`、`--baseline`、`--update-baseline`、`--from-report`、`--report-dir`；`EVAL_MODE`、`EVAL_MAX_INVOCATIONS`、`EVAL_TIMEOUT_SECONDS` 提供默认值，CLI 覆盖；无参数时行为与改动前一致；验证：`uv run python -m tests.eval` 的用例结果与退出码和改动前一致（忽略 `generated_at`），`--mode live` 在无凭据时以退出码 2 skip
- [x] 6.2 `Justfile` 增加 `eval-live`（透传 `--mode live` 与可选预算参数）与 `eval-baseline`（由最近结果生成基线）；确认 `just eval`、`just verify` 仍只跑离线；验证：`just --list` 含两个新目标，`just eval` 输出与改动前一致

## 7. 验证与文档

- [x] 7.1 用当前配置模型执行 `just eval-live`，人工检查报告：22 条执行、5 条 skipped、指标齐全、无凭据泄漏；验证：`live-latest.md` 内容与退出码
- [x] 7.2 人工 triage 后执行 `just eval-baseline` 生成并提交 `baseline.json`；再次运行 `just eval-live` 验证无回归、报告标记 `baseline: compared`；验证：两次运行的报告与 `git status`
- [x] 7.3 新增 `docs/live-agent-evaluation.md`：开启方式、预算与超时、基线 triage 与更新、退出码含义、已知缺口（无自动录制）；验证：按文档在干净环境复现一次 live 运行
- [x] 7.4 运行 `just verify` 与 `just smoke`；验证：两者全绿，且 `artifacts/eval/latest.json` 的 `mode` 为 `offline`、`model` 为空、无模型调用
- [x] 7.5 在 live CLI 启动时（任何模型构造之前）给 root logger handlers 安装日志过滤器：对 `sk-`/`nvapi`/`Authorization` 模式做脱敏替换；验证：单测捕获一条含假 key 的日志记录，断言输出为占位符、原值不出现
