## Why

异步编辑（去背景、拆层、修补、扩图、计划中的同步步骤）在后端已经能产出新 revision，但用户在画布上看不到结果：前端只在 `step_completed` 时刷新查询缓存，不更新 `useDocumentHistory` 中的文档；Worker 新建的资产又不在 session 资产接口的白名单里，手动刷新后图层图片仍然 404。

更严重的是所有 revision 写入点都没有 base revision 校验。Worker 用任务开始时的旧文档快照直接覆盖 `current_revision_id`，用户侧 PATCH 也直接写入，双方都"成功"，后提交者静默覆盖对方的整棵文档树；`revisions` 还缺 `(session_id, revision_number)` 唯一约束。结果是并发编辑丢数据、revision 号重复，多 worker 副本只会放大问题。本变更先修复这条数据闭环，它是后续所有异步能力可信可用的前提。

## What Changes

- `PATCH /api/sessions/{session_id}` 的文档更新必须携带 `base_revision_id`；所有 revision 写入（用户 PATCH、Worker 完成、计划同步步骤）改为条件更新，base 不匹配时返回 409 并携带当前 revision，不再静默覆盖。
- `revisions` 增加 `(session_id, revision_number)` 唯一约束，防止并发产生重复编号。
- Session 资产接口放行"当前文档中实际引用的 asset"；单图/批量导出与 Worker 输入读取统一校验 `asset.user_id`，消除越权读取。
- 前端在 `current_revision_id` 变化时同步文档：无本地未保存编辑则替换为服务端文档；有本地编辑则基于新 base 重新提交，冲突时明确提示而不是用旧文档覆盖 Worker 结果。
- Worker/计划完成后，新图层无需刷新即可显示；刷新后新图层资产可正常加载。

**BREAKING**: `PATCH /api/sessions/{session_id}` 的文档更新新增必填 `base_revision_id`，不携带或 base 过期的客户端会收到 422/409。需要同步重新生成前端 SDK。

## Capabilities

### New Capabilities

无新增能力；本变更修复既有数据与同步合同。

### Modified Capabilities

- `core-data-contract`: revision 版本树增加乐观并发控制与 `(session_id, revision_number)` 唯一性要求。
- `auth-and-storage`: session 文档更新合同增加 `base_revision_id`；资产读取按文档引用与 owner 授权。
- `canvas-and-webgl`: 外部 revision 到达时必须同步画布文档，并定义本地未保存编辑的冲突处理。
- `async-pipeline-and-provider`: Worker 完成提交必须带 base revision，不得覆盖更新的 revision；完成事件必须驱动画布刷新。
- `error-contract`: 新增稳定的 revision 冲突错误码与结构化 `params`（当前版本号/提交版本号）。

## Impact

- 后端：`app/models/revision.py`、`app/schemas/session.py`、`app/api/sessions.py`、`app/api/export.py`、`app/worker/worker.py`、`app/services/plan_svc.py`、Alembic 迁移。
- 前端：`features/canvas/useDocumentHistory.ts`、`pages/editor/StudioEditorPage.tsx`、生成的 API SDK。
- 测试：Worker 结果可见性、并发 PATCH/Worker 覆盖、revision 号唯一性、跨用户资产访问拒绝。
