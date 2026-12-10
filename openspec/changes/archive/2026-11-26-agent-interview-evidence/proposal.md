## Why

这个项目要作为应届生简历上的 Agent／全栈作品：面试官会追问“Agent 怎么规划、失败怎么定位、成本怎么算、改动怎么验证”，而不只看页面能不能点。当前代码已有 25 个 ToolSpec、DAG 计划引擎、异步队列、SSE 与大量测试，但这些能力缺少一条**可展示、可追问、可复现的证据链**：一次修图执行没有完整 trace，Agent 行为没有回归评测，面试材料没有绑定真实代码位置。

补上这条证据链，项目从“功能很多”变成“每个技术点都能被追问到实现细节”。

## What Changes

- 新增**执行追踪**：记录一次计划从创建到结束的每个步骤、每次 Provider 尝试（provider 名、第几次、耗时、错误原因、是否回退 mock）、汇总成本；提供按会话查询的只读 API 与前端“执行详情”视图。
- 新增**Agent 行为评测集**：固定中文指令与期望行为（工具序列、参数约束、多步确认、不支持指令、失败恢复），以夹具回放 LLM 响应，离线运行并输出 JSON／Markdown 报告，纳入 `pytest`。
- 新增**一键验证与演示**：`just verify` 汇总后端 lint／类型／单测与前端 lint／类型／单测；新增一条不依赖真实模型的端到端冒烟路径（注册 → 建会话 → mock 生成 → 计划 → 导出）。
- 新增**面试材料包**：`docs/interview/` 下按“问题 → 方案 → 代码位置 → 取舍”组织架构说明、10 个教程对应技术点、以及高频追问问答；内容只引用已验证的代码与测试。
- **不改变**现有 API 契约含义、`LayerDocument` 结构与 25 个 ToolSpec 的参数语义；trace 与评测均为附加能力。

## Capabilities

### New Capabilities

- `agent-execution-insight`: 计划与工具运行的端到端追踪，包括步骤状态、Provider 尝试明细、耗时与成本汇总、只读查询接口和前端展示。
- `agent-behavior-evaluation`: 固定指令集与期望断言、夹具化 LLM 回放、离线评测报告，用于证明 Agent 改动没有回归。
- `interview-evidence-pack`: 一键质量门禁、无真实模型的端到端冒烟、绑定代码证据的面试说明与问答材料。

### Modified Capabilities

无。现有 `tool-registry-and-dag-planner`、`provider-registry`、`async-pipeline-and-provider` 的行为契约保持不变；本变更只增加观测、评测与交付层。

## Impact

- 新增：`backend/app/services/execution_trace_svc.py`、`backend/app/api/execution_trace.py`、`backend/app/schemas/execution_trace.py`、`backend/tests/eval/`、`scripts/`、`docs/interview/`
- 修改：`backend/app/providers/base.py`（结果携带尝试明细）、`backend/app/providers/cloud_provider.py`（记录每次尝试）、`backend/app/worker/worker.py`（写入 trace）、`backend/app/main.py`（注册路由）、`Justfile`（`verify`、`smoke`）
- 数据库：`tool_runs.result_data` 扩展 trace 字段；如需独立查询索引，新增一个 Alembic 迁移
- 前端：新增执行详情面板与生成 SDK 后的类型引用；不改动现有画布与工具栏契约
- 依赖：无新增运行时依赖；评测只使用现有 `pytest`
- 不涉及：真实模型账号、GPU、Docker 交付（由既有 `2026-11-10-containerized-deployment` 负责）
