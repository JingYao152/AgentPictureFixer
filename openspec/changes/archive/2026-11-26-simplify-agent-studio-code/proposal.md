## Why

后端约 11.7k 行、前端约 8.8k 行（不含生成代码），其中存在大量无行为变化的重复与死代码：session 归属校验重复 17+ 处、两个逐行相同的上传端点、worker 9 个 handler 共用同一模板、`plan_recovery` 近一半内容重复、前端 4 份相同的 auth/me 查询与 loader、图层不可变补丁重复 11 处。这些重复会放大后续 revision CAS、取消语义和 UI 修复的改动成本。

本变更只做无行为变化的瘦身，预计删除 600–800 行（约两端总代码 4%）。先做低风险、机械、有现有测试覆盖的部分；有行为依赖的改造留到对应功能变更。

## What Changes

- 后端去重（低风险优先）：
  - 抽 `get_owned_session` 与 `SessionDetailResponse.from_state()`，替换 17 处归属校验和 4 处手工响应组装。
  - 删除 `/api/sessions/assets/upload`，保留 `/api/assets/upload`，更新 e2e helper 并重新生成 SDK。**BREAKING**: 该重复路由被移除。
  - 抽 worker 的 `_provenance()` 与 `_add_layer()`，合并两个完全相同的异常事件分支。
  - 抽 `_lock_plan()` 替换 `plan_svc` 中 5 处相同的加锁重读。
  - 抽 `plan_recovery` 的锁计划与失败写入 helper。
  - 删除 `CloudAPIProvider` 中与基类完全相同的 `generate_image_with_provenance`；纯透传方法是否 Protocol 化留到后续。
- 前端去重与死代码：
  - 抽 `useCurrentUser()` 与 `<FullScreenLoader />`，替换 4 份重复查询与 loader。
  - 抽 `patchLayer(doc, id, updater)`，替换 11 处 `layers.map` 补丁。
  - 删除确认无消费者的导出：`SUPPORTED_LANGUAGES`、`activeScrubber`/`setActiveScrubber`、`resetViewport`、`lastEvent`、`getSharedColorPipeline`（连同只为它存在的测试）。
  - 注意：`originalDocument` 与 Compare 相关状态由 `fix-editor-ux-gaps` 使用，不在本变更删除。
- 契约与配置清理：
  - 删除未使用的 `ToolSpec.handler`、`SSEEventPayload`、`PlanState`、`PROVIDER_METHODS` 及确认无读写的 schema 字段。
  - `AdjustColorParams` 改为继承 `ColorAdjustments`。
  - 声明直接使用的 `aiofiles` 依赖；标注 compose 中未接线的 MinIO。
- 明确不做：不改变 API 行为、不修改 revision/CAS 语义、不删除仍在使用的模型列（需要迁移的留到数据变更），不触碰 WebGL/pyvips 双渲染、provider 适配层、行锁与恢复逻辑。

## Capabilities

### New Capabilities

无新增能力。本变更不改变外部行为，`skip_specs: true`。

### Modified Capabilities

无。纯重构与死代码清理。

## Impact

- 后端：`app/api/sessions.py`、`app/api/assets.py`、`app/services/plan_svc.py`、`app/services/plan_recovery.py`、`app/worker/worker.py`、`app/providers/cloud_provider.py`、`app/tools/registry.py`、`app/providers/tasks.py`、`app/schemas/`、`pyproject.toml`。
- 前端：`stores/usePreferencesStore.ts`、`stores/useViewportStore.ts`、`features/agent-bar/useSSE.ts`、`features/canvas/useDocumentHistory.ts`、`features/canvas/WebGLColorPipeline.ts`、`pages/`、`features/`。
- 测试：现有后端单测/前端测试必须全绿；删除 `getSharedColorPipeline` 专属测试；e2e 上传路径调整。
- 依赖顺序：建议在 `fix-editor-ux-gaps` 之后应用，避免与 Compare/transform 修复冲突。
