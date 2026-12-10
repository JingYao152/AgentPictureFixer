## 1. Provider OCR 契约

- [x] 1.1 在 `app/providers/tasks.py` 新增 `VisionTask.OCR = "ocr"` 与 `ADAPTER_METHODS[VisionTask.OCR] = "ocr"`；验证：`cd backend && uv run python -c "from app.providers.tasks import VisionTask, ADAPTER_METHODS; print(ADAPTER_METHODS[VisionTask.OCR])"` 输出 `ocr`。
- [x] 1.2 在 `BaseVisionProvider` 增加抽象方法 `ocr(image_data: bytes) -> list[dict[str, Any]]`，在 `run_task` 增加 `VisionTask.OCR` 分支，并扩展 `TaskResult.output` 类型以容纳文字框列表；验证：`cd backend && uv run pyright` 通过，现有 provider 子类全部实现新方法。
- [x] 1.3 在 `MockVisionProvider` 实现 `ocr`，固定返回空列表并保持 `source_name="mock"`；验证：新增单测断言返回 `[]` 且不产生任何文字。
- [x] 1.4 在 `app/providers/adapters.py` 为 `FalAdapter` 实现 `ocr`：默认模型 `fal-ai/paddleocr-vl`，请求体使用 `image_url` data URI，解析上游文字与坐标并归一化为 `text`、`x`、`y`、`width`、`height`、`confidence`；验证：`httpx.MockTransport` 契约测试断言 URL、鉴权头、请求体与归一化结果。
- [x] 1.5 新增共享文字框归一化与过滤 helper（空文本、宽高 ≤ 2px、置信度 < 0.5；无置信度保留），供 worker 统一调用；验证：单测覆盖四类边界，真实 OCR 返回空列表时结果为空。
- [x] 1.6 在 `app/core/errors.py` 新增 `OCR_PROVIDER_UNAVAILABLE = "ocr.provider_unavailable"`，并在 worker 异常映射中把 OCR Mock 拒绝映射到该错误码；验证：worker 失败用例断言 `tool_run.error_code == "ocr.provider_unavailable"`。
- [x] 1.7 将 `ocr` 纳入能力查询与 provider 配置：`GET /api/providers/capabilities` 列出 `ocr` 及 `resolves_to_mock`；验证：`cd backend && uv run pytest tests/test_provider_capabilities.py -q` 通过，响应不含凭据。
- [x] 1.8 更新 `docs/testing/phase-a-report.md` 的 Phase B 能力矩阵，加入 `ocr` 默认模型、live smoke 与本地状态；验证：文档列出 fal OCR 配置示例与 `REAL_PROVIDER_TASKS=ocr` 命令。

## 2. 拆层文字提取

- [x] 2.1 在 `DecomposeLayersParams` 增加 `include_text: bool = False`，默认值保持现有行为；验证：`cd backend && uv run pytest tests/test_tools.py -q` 通过，schema 默认值为 `false`。
- [x] 2.2 在 `_run_decompose_layers` 中按 `include_text` 分支：为 `true` 时用源图调用 `VisionTask.OCR`，Mock 来源抛出 OCR 不可用错误，真实结果进入归一化；验证：worker 单测断言 Mock 分支失败、真实分支继续。
- [x] 2.3 实现文字框到画布的坐标映射：按源图宽高与 `doc.canvas_width/height` 等比缩放，排序规则为从上到下、从左到右；验证：单测覆盖源图与画布尺寸不一致的场景，文字层坐标落在画布内。
- [x] 2.4 生成文字遮罩并移除原文字：主体按遮罩挖空 alpha，背景调用 `VisionTask.INPAINT`（prompt 说明移除文字并自然修复背景）生成修复图；验证：worker 测试用固定字节输入断言主体文字区域透明、背景不再包含原文字像素。
- [x] 2.5 在主体之上插入 OCR 文字层：`kind="text"`、`role="text"`、`text_content`、画布坐标、`font_size = max(10, round(box_height * 0.72))`，按阅读顺序排列；验证：worker 测试断言每个文字框对应一个可编辑文字层，且 `update_text_layer` 能修改其内容与样式。
- [x] 2.6 为 OCR 文字层写入稳定 `source_hash`，重复拆层时先移除带 OCR 标记的旧文字层再插入；用户手工文字层与已提取物体层保持不变；验证：同一文档连续两次 `include_text=true` 不产生重复文字层，用户文字层数量不变。
- [x] 2.7 在 `result_data` 中记录 `text_layer_ids`、`text_count`、OCR provenance 与 `simulated`；验证：worker 测试断言结果字段完整，SSE 完成事件可见。
- [x] 2.8 将 `TOOL_DEADLINE_SECONDS["decompose_layers"]` 从 600 调整为 900，保持 worker 总超时 960 秒；验证：`cd backend && uv run pytest tests/test_runtime_hardening.py -q` 通过，deadline 小于 `worker_job_timeout_seconds`。
- [x] 2.9 确保新增步骤的进度单调（读取、拆层、OCR、修复、写层、完成）；验证：worker SSE 测试断言进度不下降且最终为 100。

## 3. 工具与规划器

- [x] 3.1 更新 `decompose_layers` 的 `ToolSpec` 描述与参数说明，明确 `include_text` 的可选文字提取；验证：`cd backend && uv run pytest tests/test_tools.py -q` 通过，描述包含文字提取。
- [x] 3.2 在确定性规划器中新增"拆层并识别文字"/"拆出文字层"/"decompose layers with OCR"规则，映射到 `decompose_layers` 且 `include_text=true`；普通拆层指令保持 `false`；验证：`cd backend && uv run pytest tests/test_agent.py -q` 通过。
- [x] 3.3 确认 LLM 规划器通过 `build_tool_schemas()` 自动暴露新参数；验证：新增断言 `include_text` 出现在绑定的工具 schema 中，现有 `tests/test_planner.py` 通过。
- [x] 3.4 运行 `pnpm gen:api` 并检查生成物；验证：`cd frontend && pnpm gen:api` 成功，若 OpenAPI 未变化则不产生无关 diff。

## 4. 测试与 live 验收

- [x] 4.1 新增 OCR 契约与归一化单测：四种过滤边界、无置信度保留、源分辨率坐标；验证：`cd backend && uv run pytest tests/test_providers.py tests/test_cloud_provider.py -q` 通过。
- [x] 4.2 新增 worker 拆层文字测试：文字层创建、坐标缩放、原文字移除、幂等、用户文字层保留、Mock 失败、真实零文字成功；验证：`cd backend && uv run pytest tests/test_worker.py -q` 通过。
- [x] 4.3 在 `tests/test_real_provider_smoke.py` 增加 `ocr` live smoke：用 pyvips 生成带文字的测试图，`REAL_PROVIDER_TASKS=ocr` 时断言返回非空文字框并记录延迟；无凭据时 skip；验证：`REAL_PROVIDER_SMOKE=1 REAL_PROVIDER_TASKS=ocr uv run pytest tests/test_real_provider_smoke.py -q -m live`。
- [x] 4.4 增加一次可选的 live 拆层验收：真实 OCR + 真实 inpaint 走完 `decompose_layers(include_text=true)`，断言 Revision、文字层数量与导出结果；无凭据时 skip；验证：live 用例记录到测试报告。
- [x] 4.5 更新 `docs/testing/phase-a-report.md`：记录 Mock 单测、live OCR 结果、已知限制（字体/颜色不匹配、旋转文字近似框）；验证：报告包含新增验收矩阵行。

## 5. 验收

- [x] 5.1 后端门禁：`cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest -q`；验证：全部通过。
- [x] 5.2 前端门禁：`cd frontend && npx @biomejs/biome check --write src && pnpm typecheck && pnpm test`；验证：全部通过。
- [x] 5.3 默认行为回归：不传 `include_text` 的拆层不调用 OCR；验证：provider 调用计数为 0，现有拆层 E2E 通过。
- [x] 5.4 文档与配置收尾：`docs/testing/phase-a-report.md` 写明 fal `tasks` 需加入 `ocr`、`task_models.ocr` 可覆盖、`include_text` 默认关闭；验证：按文档配置后能力查询显示 `ocr` 为真实 provider。
