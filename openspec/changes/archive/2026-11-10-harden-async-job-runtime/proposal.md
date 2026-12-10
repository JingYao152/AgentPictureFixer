## Why

单机部署下系统最先崩的不是 Worker，而是 API 的数据库连接池：SSE 生成器持有请求级 `AsyncSession` 直到流结束，默认池只有 5+10，约 15 个编辑器标签页（含忘记关闭的旧标签、移动端重连）就能耗尽连接，之后所有需要 DB 的请求在 30s 后失败。`POST /plans` 的 LLM 调用、`/export` 的 pyvips 渲染、`/segment-point` 的 provider 调用也都在未提交事务中间持有连接。

任务生命周期同样不闭环：`job_timeout=300s` 小于 `outpaint+upscale` 最坏 4×120s=480s；超时后 ARQ 重投，重试看到 `status != queued` 直接返回并被记为成功，run 永久卡在 `running`；独立 `/execute-tool`、`/generate` 创建的 run 没有任何看门狗，也没有查询/取消接口。Provider 429/5xx 立即重试且无限流，同步 CPU 工作阻塞事件循环。多用户并发时这些缺陷会叠加。本变更把异步运行时做成可观测、可取消、有上限的闭环。

## What Changes

- SSE 只在快照查询期间使用短生命周期 DB session，流式阶段不持有连接；显式配置连接池大小与 `pool_timeout`；LLM/provider/渲染等外部调用移出未提交事务；同步 CPU 工作放入 `asyncio.to_thread`。
- 所有 `ToolRun` 都有超时看门狗，超时置 `failed` 并广播事件；ARQ 设置 `max_tries=1`，禁止"重试看到 running 就返回成功"；长任务拆分或按工具配置 timeout，保证 `job_timeout` 不小于单任务最坏耗时。
- 新增 `GET /api/tool-runs/{run_id}` 与取消端点；取消 running 会置 `cancelled`，晚到的 provider 结果不得覆盖终态；取消计划返回真实状态而不是仍为 `running`。
- Provider 可重试错误使用指数退避 + 抖动；增加每 provider 与每用户的并发上限、每用户队列配额与排队上限；429 不立即重试。
- SSE 快照只回放活跃或近期 run，重连不再把历史成功/失败当成新事件重复触发。
- 前端消费取消/超时终态并停止进度显示。

**BREAKING**: 新增 tool-run 查询/取消端点；取消运行中计划的响应语义从"仍 running"改为明确的取消终态或"正在取消"。

## Capabilities

### New Capabilities

无新增能力；本变更强化既有异步运行时合同。

### Modified Capabilities

- `async-pipeline-and-provider`: 定义任务超时、重试、取消、看门狗、SSE 快照范围与终态不可回退的要求。
- `core-data-contract`: DB session 生命周期、连接池配置，以及流式/外部调用期间不得持有连接。
- `provider-registry`: 可重试错误的退避策略、并发上限与队列上限。
- `error-contract`: 新增 job timeout、job cancelled、job not found、provider rate limited 等稳定错误码。

## Impact

- 后端：`app/api/events.py`、`app/core/database.py`、`app/api/export.py`、`app/api/segmentation.py`、`app/services/plan_svc.py`、`app/worker/worker.py`、`app/services/queue_svc.py`、`app/providers/cloud_provider.py`、`app/providers/adapters.py`、`app/services/plan_recovery.py`、新增 tool-run 路由。
- 部署：连接池环境变量、worker 并发/超时配置。
- 前端：SSE 消费、取消与超时状态的 UI 呈现。
- 测试：连接池耗尽、15+ SSE 并发、worker 被杀恢复、长任务超时、取消竞态、429 退避。
