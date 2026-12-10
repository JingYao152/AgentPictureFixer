## 1. 配置与视觉观察 Schema

- [x] 1.1 在 `backend/app/core/config.py` 新增 `planner_vision_enabled: bool = True` 与 `vlm_model: str | None = None`，并在 `backend/.env.example` 补充说明；验证：`cd backend && uv run python -c "from app.core.config import Settings; s = Settings(); assert s.planner_vision_enabled is True"` 通过
- [x] 1.2 新增 `backend/app/schemas/vision_observe.py` 定义 `TextLayoutIssue`、`ImageDiagnostics` 与 `CanvasObservation` Pydantic 模型；验证：`cd backend && uv run pyright app/schemas/vision_observe.py` 无错误

## 2. 缩略图渲染与 `pyvips` 量化体检

- [x] 2.1 新增 `backend/app/services/vision_observe_svc.py` 实现 `render_observation_thumbnail`：空文档跳过渲染，非空文档对栅格源图按 `thumb_scale`（长边 ≤768px）预降采样后复用 `render_svc` 调色合成 JPEG（`Q=80`），存在活跃选区时叠加半透明洋红高亮与白色轮廓，并以 `vision_thumb:{revision_id}:{mask_asset_id}` 缓存至 Redis（TTL 300s）；验证：`cd backend && uv run pytest tests/test_vision_observe.py -k thumbnail` 通过
- [x] 2.2 在 `vision_observe_svc.py` 实现 `analyze_image_diagnostics`：计算 `mean_luma`、`luma_std`、`highlight_clip_pct`、`shadow_clip_pct`、`channel_means`、`sharpness_score`，并复用 `render_svc._render_text` 与 `Transform2D` 旋转矩阵检测文字越界与背景对比度（`< 2.5`）；验证：`cd backend && uv run pytest tests/test_vision_observe.py -k diagnostics` 覆盖过曝、偏色、旋转文字越界与低对比度

## 3. 多模态规划上下文组装

- [x] 3.1 升级 `backend/app/agent/planner.py` 与 `backend/app/services/agent_svc.py`：历史消息剥离图片，仅最新 `HumanMessage` 附带缩略图 `image_url` 与 `ImageDiagnostics` 摘要；当配置独立 `vlm_model` 时先生成 ≤120 字视觉描述再交给纯文本 `planner_model`；验证：`cd backend && uv run pytest tests/test_plan_engine.py -k multimodal` 覆盖单阶段、两阶段与历史图片剥离

## 4. 选区契约解耦与前置校验

- [x] 4.1 在 `backend/app/core/errors.py` 新增 `ErrorCode.SELECTION_REQUIRED = "selection.required"`，并在 `frontend/src/i18n/locales/en.json` 与 `zh-CN.json` 补充对应本地化文案；验证：`cd frontend && pnpm test -- errorCodes` 通过
- [x] 4.2 将 `backend/app/tools/defs.py` 中 `EraseSelectionParams.mask_asset_id` 与 `ReplaceSelectionParams.mask_asset_id` 改为 `uuid.UUID | None = None`，并在 `backend/app/agent/validator.py` 增加上下文感知校验（无显式 `mask_asset_id` 时要求存在活跃选区或上游 `select_region_by_prompt` 依赖）；验证：`cd backend && uv run pytest tests/test_plan_engine.py -k selection` 通过
- [x] 4.3 在 `backend/app/api/sessions.py` 的 `execute_tool` 入口校验 `erase_selection` / `replace_selection`：无显式 `mask_asset_id` 且当前修订无活跃选区时返回 HTTP 422 `selection.required`；验证：`cd backend && uv run pytest tests/test_worker.py -k selection_required` 通过

## 5. 契约同步与全量验证

- [x] 5.1 运行 `pnpm gen:api` 同步 OpenAPI 与前端 SDK，并在 `backend/tests/eval/cases.json` 补充 `select_region_by_prompt -> erase_selection` 链式规划用例；验证：`cd backend && uv run python -m tests.eval && cd ../frontend && pnpm typecheck` 通过
- [x] 5.2 运行全量门禁与 OpenSpec 校验；验证：`just verify && openspec validate add-vlm-canvas-observation --strict` 全部通过（注：全仓 `ruff check .` 仅在未修改的既有文件 `backend/app/providers/local_cv_adapter.py:228` 存在 `ANN401`，本次变更涉及文件 `ruff check` / `ruff format`、`pyright`、`pytest` 462 passed、`vitest` 130 passed、`eval` 17/17、`biome`、`tsc -b` 与 `openspec validate` 均通过）
