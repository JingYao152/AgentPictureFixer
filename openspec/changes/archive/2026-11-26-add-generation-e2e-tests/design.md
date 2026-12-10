## Context

后端已有 227 个离线单测、前端 57 个 Vitest 用例；真实 provider 只有一个 `REAL_PROVIDER_SMOKE=1` 门控的 smoke 文件，且其中 `remove_background` 用例假设了不存在的真实 provider。仓库有 `playwright` 依赖但没有配置或用例。当前 `.env` 中只有 `nvidia-genai` 的 `generate` provider，其余 6 个任务由 Mock 兜底。Postgres 监听 5433、Redis 监听 6379，后端/前端/worker 未常驻。动机见 `proposal.md`。

## Goals / Non-Goals

**Goals:**

- 默认测试保持离线、可重复、零成本；真实调用必须显式开启。
- 覆盖真实生图从 HTTP 请求到数据库 Revision 与导出文件的完整路径。
- 为 Mock 任务提供结构正确的管线验收，不冒充图像质量验收。
- 建立可复用的浏览器冒烟入口，后续 Phase B/C 直接扩展。
- 成本与配额可控：单次 live 运行有明确调用上限。

**Non-Goals:**

- 不接入 BiRefNet / SAM-2 / LaMa / IC-Light / 超分等真实 provider。
- 不补 `extract_object_to_layer`、`select_region_by_prompt` 的 worker 分支。
- 不改变 `segment-point` 的 503 策略。`aspect_ratio` 已由 `fix-editor-ux-gaps` 修复，不在本变更范围内。
- 不引入 Testcontainers、CI 托管数据库或云端浏览器农场。
- 不修改产品代码，除非测试暴露的问题以单独变更处理。

## Decisions

1. **两条测试泳道，用环境变量门控。**
   - 默认 `pytest`：仅离线测试，不访问外网。
   - `REAL_PROVIDER_SMOKE=1`：真实生图适配器与最小 API 调用。
   - `E2E=1`：需要 Postgres/Redis/后端/worker 的集成测试。
   替代方案是拆成独立测试目录/项目，配置重复且容易漏跑；用 marker + env gate 最简单。

2. **真实生图测试只走 `generate`，并设调用上限。**
   单次运行默认最多 6 次生成、`count<=2`；`count=4`、非方图与 `schnell` 作为显式 opt-in 用例。理由：NIM 免费层约 40 RPM，调试时 429 会污染结论。

3. **API/Worker E2E 使用真实 Postgres + Redis，不使用事务回滚。**
   ARQ worker 在独立进程/连接中写库，事务回滚无法覆盖。每个用例创建唯一邮箱用户与会话，teardown 删除用户级联数据；测试前置检查 `/api/health`、Redis ping 与 worker 心跳/队列可用性。

4. **Mock 管线验收只断言结构不变量。**
   断言 ToolRun 状态、SSE 事件序列、Revision 编号、图层角色/数量、导出可解码；不断言像素内容或视觉质量。真实质量断言留到 Phase B。

5. **已知缺陷用 `xfail(strict=True)` 记录期望行为。**
   例如 NVIDIA 适配器尚未校验 `finishReason`：测试按"非成功 `finishReason` 应映射为 `SERVICE_ERROR`"的期望写，标记 xfail 并附缺陷说明；修复变更落地后自动转为 XPASS 失败，提醒移除标记。避免把错误行为固化成断言。`aspect_ratio` 曾以同样方式跟踪，已随 `fix-editor-ux-gaps` 修复并移除标记。

6. **浏览器 E2E 采用 Playwright + 外部已启动服务，不用 webServer 拉起全栈。**
   Playwright `webServer` 无法方便地同时管理 API、worker、Redis 与 DB，容易制造隐藏的启动顺序问题。测试前置脚本检查 `5173`、`8000`、Redis、worker 可用；不满足时跳过并给出可执行提示。

7. **测试数据与文件隔离。**
   使用唯一邮箱后缀、唯一会话标题；本地存储写入临时目录；teardown 删除会话/用户。真实生成的图片只保留在报告目录，不进入仓库。

## Risks / Trade-offs

- [live 测试消耗 credits 与触发 429] → 默认跳过，显式开关 + 调用上限 + 失败不自动重试整轮。
- [网络抖动导致 flaky] → live 用例允许一次重试，但记录重试次数；非 200 结果按错误映射断言，不重跑整个套件。
- [E2E 依赖本地服务，容易"环境没起就红"] → 前置健康检查，缺失时 skip 并打印启动命令。
- [Mock 任务测试给人"功能已完成"的错觉] → 用例名与报告显式标注 `mock-pipeline`，报告单独分区。
- [Playwright 增加前端依赖体积] → 已有 `playwright` devDependency，不新增包；仅补配置与脚本。
- [测试数据污染本地库] → 唯一标识 + teardown 删除；失败时保留现场并打印清理命令。

## Migration Plan

- 无数据库或 API 迁移。
- 新增测试命令入口（Justfile 或文档），默认行为不变。
- 回滚：删除测试文件与 Playwright 配置即可，不影响产品代码。

## Open Questions

无。
