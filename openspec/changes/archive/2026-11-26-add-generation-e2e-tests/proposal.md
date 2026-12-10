## Why

真实 NVIDIA 生图已经可用，但现有测试以 mock provider 和组件级测试为主，没有覆盖"浏览器 → API → ARQ worker → Redis SSE → 数据库 Revision → 导出"的真实链路。非生图任务当前只有 Mock，若等到全部 provider 接入后再统一测试，真实生图路径的集成缺陷会被长期掩盖，测试基建也会被推迟。

本变更只建立 **Phase A** 测试基线：真实生图 + 现有链路回归 + Mock 任务的管线级验收。非生图任务的图像质量验收留到对应 provider 落地后的 Phase B。

## What Changes

- 新增 live-gated 真实生图测试：URL/body 契约、方图与非方图、`count=1/2/4`、`schnell` 步数、403/404/429/超时映射。
- 拆出现有真实 smoke 测试：`generate` 用例可在缺失其他真实 provider 时单独运行；非生图 smoke 明确标记为 provider 缺失时跳过。
- 新增 API E2E 测试：测试账号注册/登录、创建会话、`generate` 202、SSE 进度、候选资产下载、选图 Revision、导出单图/批量 ZIP、越权。
- 新增 Worker/计划 E2E：作业状态机、进度事件、失败与 strict 模式、计划确认/取消/重试、并发会话隔离。
- 新增 Mock 管线验收：非生图任务只断言状态、事件、Revision、图层结构与导出，不对 Mock 图像做质量断言。
- 新增 Playwright 浏览器冒烟：生成 → 候选抽屉 → 选图 → 画布 → 导出；当前仓库有依赖但无配置与用例。
- 记录测试矩阵与已知缺陷清单（不修改产品行为）。
- 明确非目标：不接入非生图 provider，不补 `extract_object_to_layer` / `select_region_by_prompt` 的 worker 分支，不改变 `segment-point` 的 503 策略。`aspect_ratio` 缺陷已由 `fix-editor-ux-gaps` 修复，其回归由 3.6 覆盖。

## Capabilities

### New Capabilities

无新增能力；本变更只增加测试工具与用例，不改变产品行为。`skip_specs: true`。

### Modified Capabilities

无。

## Impact

- `backend/tests/`：真实生图、API E2E、Worker/SSE、管线验收。
- `frontend/`：新增 Playwright 配置与冒烟用例，必要时补脚本。
- `Justfile` 或测试命令文档：增加 live/E2E 运行入口。
- 不涉及 API schema、数据库迁移、生产依赖或前端产品代码。
