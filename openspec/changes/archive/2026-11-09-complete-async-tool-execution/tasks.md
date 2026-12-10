## 1. 文档契约

- [x] 1.1 在 `LayerNode` 增加可选 `source_hash: str | None`，默认 `None`；验证：`cd backend && uv run pytest tests/test_schemas.py -q`，旧 JSON 无该字段仍可反序列化。
- [x] 1.2 运行 `cd frontend && pnpm gen:api` 并执行 `pnpm typecheck`；验证：生成的 `LayerNode` 类型包含可选 `source_hash`，无类型错误。
- [x] 1.3 如参数语义需要收紧，更新 `ExtractObjectParams` / `SelectRegionParams` 的校验；验证：`tests/test_tools.py` 覆盖非法参数拒绝。
- [x] 1.4 为 `OutpaintUpscaleParams` 增加 `target × scale <= 8192` 的 model validator；验证：越界参数在 API 入队前返回 422。
- [x] 1.5 为 `execute-tool` 增加注册表与 schema 校验：只接受 `ASYNC_WORKER` 工具，非法参数不创建 ToolRun；验证：`tests/test_sessions.py` 覆盖未知工具、同步工具、非法参数。

## 2. Worker 分支

- [x] 2.1 实现 `select_region_by_prompt`：SEGMENT(prompt) → 保存 mask Asset → `SelectionService.commit`；验证：`tests/test_worker.py` 断言 mask id、Redis 选区、revision 未变、进度事件。
- [x] 2.2 实现 `extract_object_to_layer`：显式 mask → active selection → prompt 分割；全尺寸抠图新图层 + 源图层打孔；验证：断言图层数量 / role / transform / `source_hash` / 新 revision。
- [x] 2.3 提取幂等：同一源图层 + mask 重复执行返回既有图层；验证：连续两次运行后图层数量不变，第二次 `result_data` 指向既有图层。
- [x] 2.4 源图层已是 `role="object"` 时拒绝提取；验证：运行 failed，错误信息稳定，无新 revision。
- [x] 2.5 实现 `replace_background`：抠图 → 生成背景 → 插入 z=0 背景层；验证：断言前景层资产为抠图、背景层存在、新 revision、两次 provenance。
- [x] 2.6 实现 `outpaint_and_upscale`：target 尺寸扩图 + 边界 mask INPAINT + 可选 UPSCALE；验证：断言最终画布 = target × scale、边界非空、文档拍平为单 base 层。
- [x] 2.7 移除默认成功分支：未处理的 `ASYNC_WORKER` 工具抛错并走失败路径；验证：断言 ToolRun failed、error 事件、无 `step_completed` 成功事件，错误码为 `TASK_EXECUTION_FAILED`。
- [x] 2.8 提取图层复制源图层的 transform / opacity / adjustments，并拒绝 text 或无 asset 源图层；验证：`tests/test_worker.py` 断言外观字段一致与失败路径。
- [x] 2.9 换背景生成尺寸上限处理：生成图尺寸取 `min(canvas, 4096)` 后 cover 到画布；验证：大画布用例断言不触发上游尺寸拒绝。

## 3. 事件、进度与失败

- [x] 3.1 四个新 / 修正分支发布单调 0–100 进度；验证：`tests/test_worker.py` 断言进度序列非递减且含终态。
- [x] 3.2 `result_data` 记录 provenance、新 revision id、mask id（选区）等；验证：序列化断言且不含凭据。
- [x] 3.3 strict / hybrid 模式失败语义：strict 下 provider 失败不落 mock；hybrid 下披露 fallback reason；验证：两组用例分别断言。
- [x] 3.4 plan 关联：异步步骤完成后推进父计划；验证：`tests/test_plan_engine.py` 覆盖新工具的 step 完成。

## 4. 测试

- [x] 4.1 使用 fake provider + 真实 pyvips 覆盖四个工具的 happy path；验证：`cd backend && uv run pytest tests/test_worker.py -q` 全绿。
- [x] 4.2 覆盖失败路径：分割无 provider、生成失败、inpaint 失败、缺失 revision；验证：每个场景得到 failed + error 事件。
- [x] 4.3 覆盖 SSE 事件序列与选区持久化；验证：`tests/test_events.py` 与 `tests/test_selection.py` 全绿。
- [x] 4.4 覆盖 document 序列化与导出：带 `source_hash` 的文档可导出；验证：`tests/test_export_fidelity.py` 全绿。

## 5. 验证

- [x] 5.1 后端门禁：`cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`。
- [x] 5.2 前端门禁：`cd frontend && npx @biomejs/biome check src && pnpm typecheck`。
- [x] 5.3 在下方映射表记录每个 spec scenario 对应的测试名。

## Scenario → Test Mapping

| Scenario | Test |
| --- | --- |
| Registered asynchronous tool executes | `test_worker.py::test_every_async_tool_has_handler` |
| Unhandled asynchronous tool fails | `test_worker.py::test_unhandled_async_tool_fails` |
| Selection-only tool | `test_worker.py::test_select_region_by_prompt_commits_selection` |
| Object extraction is idempotent | `test_worker.py::test_extract_object_is_idempotent` |
| Extraction inherits source appearance | `test_worker.py::test_extract_object_inherits_appearance` |
| Extraction rejects a non-raster source | `test_worker.py::test_extract_object_rejects_non_raster_source` |
| Outpaint respects document limits | `test_tools.py::test_outpaint_rejects_oversized_result`, `test_sessions.py::test_execute_tool_rejects_invalid_params` |
| Unknown or synchronous tool rejected | `test_sessions.py::test_execute_tool_rejects_unknown_or_sync` |
| Invalid parameters rejected | `test_sessions.py::test_execute_tool_rejects_invalid_params` |
| Valid asynchronous tool enqueued | `test_sessions.py::test_execute_tool_enqueues_valid_async_tool` |
| Prompt-guided selection completes without a revision | `test_worker.py::test_select_region_does_not_create_revision` |
| Background replacement composes foreground and generated background | `test_worker.py::test_replace_background_composes` |
| Outpaint honors target dimensions | `test_worker.py::test_outpaint_and_upscale_target_dimensions` |
| Prompt-guided mask is committed | `test_worker.py::test_select_region_by_prompt_commits_selection` |
| Selection is consumed by a downstream tool | `test_selection.py::test_downstream_tool_uses_prompt_selection` |
| Segmentation unavailable | `test_worker.py::test_select_region_without_provider_fails` |
| Job failure handling and error emission | `test_worker.py::test_execute_tool_job_failure`, `test_worker.py::test_inpaint_failure_marks_run_failed`, `test_worker.py::test_replace_background_generation_failure`, `test_worker.py::test_extract_object_with_missing_revision_fails` |
| Strict / hybrid fallback semantics | `test_cloud_provider.py::test_strict_mode_disables_mock_fallback`, `test_cloud_provider.py::test_task_priority_order_and_fallback`, `test_cloud_provider.py::test_fallback_reason_and_logs_never_contain_credentials` |
| Async step advances its parent plan | `test_plan_engine.py::test_new_async_tools_complete_their_plan_step` |
| Extracted layer provenance round-trip | `test_schemas.py::test_source_hash_round_trip`, `test_export_fidelity.py::test_extracted_layer_with_source_hash_exports` |
